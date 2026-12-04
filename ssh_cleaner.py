#!/usr/bin/env python3
"""Desktop GUI application to permanently delete ~/.ssh or a particular SSH directory."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from ssh_cleaner_core import (
    DirectorySummary,
    UnsafeTargetError,
    format_bytes,
    get_default_ssh_dir,
    inspect_ssh_dir,
    is_standard_ssh_name,
    normalize_input_path,
    permanently_delete_directory,
    permanently_delete_entries,
    validate_target_dir,
)


class ConfirmDeleteDialog(tk.Toplevel):
    """Modal confirmation dialog before permanent deletion."""

    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        target_label: str,
        details: str,
        require_typed_delete: bool = False,
    ) -> None:
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.confirmed = False
        self._require_typed = require_typed_delete
        self._ack_var = tk.BooleanVar(value=False)
        self._typed_var = tk.StringVar(value="")

        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)

        header = ttk.Label(
            frame,
            text="Permanent Deletion Warning",
            font=("TkDefaultFont", 12, "bold"),
            foreground="#b91c1c",
        )
        header.pack(anchor="w")

        ttk.Label(
            frame,
            text=f"Target: {target_label}",
            font=("TkDefaultFont", 10, "bold"),
            wraplength=460,
        ).pack(anchor="w", pady=(8, 4))

        ttk.Label(
            frame,
            text=details,
            wraplength=460,
            justify="left",
        ).pack(anchor="w", pady=(0, 10))

        ttk.Checkbutton(
            frame,
            text="I understand this permanently deletes the data (bypasses Trash).",
            variable=self._ack_var,
            command=self._update_button_state,
        ).pack(anchor="w", pady=(0, 8))

        if self._require_typed:
            ttk.Label(
                frame,
                text="This folder is not named '.ssh'. Type DELETE to confirm:",
                foreground="#991b1b",
            ).pack(anchor="w")
            entry = ttk.Entry(frame, textvariable=self._typed_var, width=28)
            entry.pack(anchor="w", pady=(4, 10))
            entry.bind("<KeyRelease>", lambda _e: self._update_button_state())

        btn_row = ttk.Frame(frame)
        btn_row.pack(fill="x", pady=(6, 0))

        ttk.Button(btn_row, text="Cancel", command=self._cancel).pack(side="right", padx=(8, 0))
        self._confirm_btn = tk.Button(
            btn_row,
            text="Delete Permanently",
            bg="#dc2626",
            fg="white",
            activebackground="#b91c1c",
            activeforeground="white",
            disabledforeground="#fca5a5",
            state="disabled",
            command=self._confirm,
            padx=12,
            pady=4,
            relief="flat",
        )
        self._confirm_btn.pack(side="right")

        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.update_idletasks()
        self._center_on_parent(parent)
        self.wait_window(self)

    def _center_on_parent(self, parent: tk.Misc) -> None:
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        w = self.winfo_width()
        h = self.winfo_height()
        x = px + max((pw - w) // 2, 0)
        y = py + max((ph - h) // 2, 0)
        self.geometry(f"+{x}+{y}")

    def _update_button_state(self) -> None:
        ready = self._ack_var.get()
        if self._require_typed:
            ready = ready and (self._typed_var.get().strip() == "DELETE")
        self._confirm_btn.configure(state="normal" if ready else "disabled")

    def _confirm(self) -> None:
        self.confirmed = True
        self.destroy()

    def _cancel(self) -> None:
        self.confirmed = False
        self.destroy()


class SshCleanerApp(tk.Tk):
    """Main Tkinter window for SSH Cleaner."""

    def __init__(self) -> None:
        super().__init__()
        self.title("SSH Directory Cleaner")
        self.geometry("760x560")
        self.minsize(640, 480)

        self._path_var = tk.StringVar(value=str(get_default_ssh_dir()))
        self._status_var = tk.StringVar(value="Ready")
        self._summary: DirectorySummary | None = None

        self._build_ui()
        self.refresh_inspection()

    def _build_ui(self) -> None:
        root = ttk.Frame(self, padding=14)
        root.pack(fill="both", expand=True)

        # Header
        ttk.Label(
            root,
            text="SSH Directory Cleaner",
            font=("TkDefaultFont", 14, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            root,
            text="Permanently remove ~/.ssh or a particular SSH directory (or selected keys/subdirectories inside it).",
            foreground="#4b5563",
        ).pack(anchor="w", pady=(2, 12))

        # Target directory selector
        target_frame = ttk.LabelFrame(root, text="Target SSH Directory", padding=10)
        target_frame.pack(fill="x", pady=(0, 10))

        path_row = ttk.Frame(target_frame)
        path_row.pack(fill="x")

        path_entry = ttk.Entry(path_row, textvariable=self._path_var)
        path_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        path_entry.bind("<Return>", lambda _e: self.refresh_inspection())

        ttk.Button(path_row, text="Inspect", command=self.refresh_inspection).pack(side="left", padx=(0, 6))
        ttk.Button(path_row, text="Browse...", command=self._browse_directory).pack(side="left", padx=(0, 6))
        ttk.Button(path_row, text="Default (~/.ssh)", command=self._select_default).pack(side="left")

        ttk.Label(
            target_frame,
            textvariable=self._status_var,
            foreground="#1f2937",
            wraplength=700,
        ).pack(anchor="w", pady=(8, 0))

        # Contents preview
        list_frame = ttk.LabelFrame(root, text="Directory Contents", padding=10)
        list_frame.pack(fill="both", expand=True, pady=(0, 10))

        columns = ("name", "kind", "size")
        self._tree = ttk.Treeview(list_frame, columns=columns, show="headings", selectmode="extended")
        self._tree.heading("name", text="Name")
        self._tree.heading("kind", text="Type")
        self._tree.heading("size", text="Size / Contents")
        self._tree.column("name", width=360, anchor="w")
        self._tree.column("kind", width=110, anchor="center")
        self._tree.column("size", width=180, anchor="e")

        scrollbar = ttk.Scrollbar(list_frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=scrollbar.set)
        self._tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self._tree.bind("<<TreeviewSelect>>", lambda _e: self._update_action_buttons())

        # Action buttons
        action_row = ttk.Frame(root)
        action_row.pack(fill="x", pady=(0, 10))

        ttk.Button(action_row, text="Select All", command=self._select_all_entries).pack(side="left", padx=(0, 6))
        ttk.Button(action_row, text="Clear Selection", command=self._clear_selection).pack(side="left")

        self._delete_entire_btn = tk.Button(
            action_row,
            text="Delete Entire Directory Permanently",
            bg="#dc2626",
            fg="white",
            activebackground="#b91c1c",
            activeforeground="white",
            disabledforeground="#fca5a5",
            command=self._delete_entire_directory,
            padx=12,
            pady=5,
            relief="flat",
        )
        self._delete_entire_btn.pack(side="right", padx=(8, 0))

        self._delete_selected_btn = tk.Button(
            action_row,
            text="Delete Selected Items",
            bg="#ea580c",
            fg="white",
            activebackground="#c2410c",
            activeforeground="white",
            disabledforeground="#fdba74",
            command=self._delete_selected_entries,
            padx=12,
            pady=5,
            relief="flat",
        )
        self._delete_selected_btn.pack(side="right")

        # Log output
        log_frame = ttk.LabelFrame(root, text="Activity Log", padding=8)
        log_frame.pack(fill="x")

        self._log_text = tk.Text(log_frame, height=5, state="disabled", wrap="word")
        self._log_text.pack(fill="x")

    def _append_log(self, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        self._log_text.configure(state="normal")
        self._log_text.insert("end", f"[{timestamp}] {message}\n")
        self._log_text.see("end")
        self._log_text.configure(state="disabled")

    def _select_default(self) -> None:
        self._path_var.set(str(get_default_ssh_dir()))
        self.refresh_inspection()

    def _browse_directory(self) -> None:
        current = self._path_var.get().strip()
        initial = str(Path.home())
        if current:
            candidate = normalize_input_path(current)
            if candidate.exists() and candidate.is_dir():
                initial = str(candidate)
            elif candidate.parent.exists():
                initial = str(candidate.parent)

        chosen = filedialog.askdirectory(
            parent=self,
            title="Select SSH Directory (Right-click to show hidden folders like .ssh)",
            initialdir=initial,
            mustexist=True,
        )
        if chosen:
            self._path_var.set(chosen)
            self.refresh_inspection()

    def refresh_inspection(self) -> None:
        for item in self._tree.get_children():
            self._tree.delete(item)

        raw_path = self._path_var.get()
        ok, target, err = validate_target_dir(raw_path)

        if target is None:
            self._summary = None
            self._status_var.set(err)
            self._update_action_buttons()
            return

        summary = inspect_ssh_dir(target)
        self._summary = summary

        if not ok:
            self._status_var.set(err)
            self._update_action_buttons()
            return

        for entry in summary.entries:
            if entry.kind == "dir":
                size_label = f"{format_bytes(entry.size_bytes)} ({entry.child_count} items)"
            elif entry.kind == "symlink":
                size_label = "symlink"
            else:
                size_label = format_bytes(entry.size_bytes)

            self._tree.insert("", "end", iid=entry.name, values=(entry.name, entry.kind, size_label))

        warn_note = "" if is_standard_ssh_name(target) else " [Warning: folder is not named '.ssh']"
        self._status_var.set(
            f"Valid directory: {summary.path} — "
            f"{summary.file_count} files, {summary.dir_count} subdirectories, "
            f"{summary.symlink_count} symlinks ({format_bytes(summary.total_bytes)}){warn_note}"
        )
        self._update_action_buttons()

    def _update_action_buttons(self) -> None:
        raw_path = self._path_var.get()
        ok, _target, _err = validate_target_dir(raw_path)
        has_selection = len(self._tree.selection()) > 0
        self._delete_entire_btn.configure(state="normal" if ok else "disabled")
        self._delete_selected_btn.configure(state="normal" if (ok and has_selection) else "disabled")

    def _select_all_entries(self) -> None:
        children = self._tree.get_children()
        if children:
            self._tree.selection_set(children)
            self._update_action_buttons()

    def _clear_selection(self) -> None:
        self._tree.selection_remove(self._tree.selection())
        self._update_action_buttons()

    def _delete_entire_directory(self) -> None:
        raw_path = self._path_var.get()
        ok, target, err = validate_target_dir(raw_path)
        if not ok or target is None:
            messagebox.showerror("Invalid Target", err, parent=self)
            return

        summary = inspect_ssh_dir(target)
        non_ssh = not is_standard_ssh_name(target)
        details = (
            f"This will permanently delete the entire directory and all contents:\n"
            f"• Files: {summary.file_count}\n"
            f"• Subdirectories: {summary.dir_count}\n"
            f"• Symlinks: {summary.symlink_count}\n"
            f"• Total size: {format_bytes(summary.total_bytes)}\n\n"
            "You may lose SSH access to servers and Git repositories if keys are not backed up."
        )

        dialog = ConfirmDeleteDialog(
            self,
            title="Confirm Entire SSH Directory Deletion",
            target_label=str(target),
            details=details,
            require_typed_delete=non_ssh,
        )
        if not dialog.confirmed:
            return

        try:
            result = permanently_delete_directory(str(target), confirm_non_ssh=non_ssh)
        except UnsafeTargetError as exc:
            messagebox.showerror("Blocked", str(exc), parent=self)
            self._append_log(f"Blocked: {exc}")
            return

        if result.success:
            self._append_log(
                f"Permanently deleted directory {target} ({format_bytes(result.bytes_freed)} freed)."
            )
            messagebox.showinfo("Deleted", f"Permanently deleted:\n{target}", parent=self)
        else:
            msg = "\n".join(result.errors)
            self._append_log(f"Error: {msg}")
            messagebox.showerror("Deletion Error", msg, parent=self)

        self.refresh_inspection()

    def _delete_selected_entries(self) -> None:
        selected = list(self._tree.selection())
        if not selected:
            return

        raw_path = self._path_var.get()
        ok, target, err = validate_target_dir(raw_path)
        if not ok or target is None:
            messagebox.showerror("Invalid Target", err, parent=self)
            return

        preview_items = "\n".join(f"• {name}" for name in selected[:12])
        if len(selected) > 12:
            preview_items += f"\n• ... and {len(selected) - 12} more"

        dialog = ConfirmDeleteDialog(
            self,
            title="Confirm Selected Item Deletion",
            target_label=f"{len(selected)} item(s) inside {target}",
            details=f"Selected items to permanently delete:\n{preview_items}",
            require_typed_delete=False,
        )
        if not dialog.confirmed:
            return

        try:
            result = permanently_delete_entries(str(target), selected)
        except UnsafeTargetError as exc:
            messagebox.showerror("Blocked", str(exc), parent=self)
            self._append_log(f"Blocked: {exc}")
            return

        if result.deleted_paths:
            self._append_log(
                f"Deleted {len(result.deleted_paths)} item(s) from {target} "
                f"({format_bytes(result.bytes_freed)} freed)."
            )
        if result.errors:
            msg = "\n".join(result.errors)
            self._append_log(f"Errors: {msg}")
            messagebox.showerror("Partial Error", msg, parent=self)
        elif result.success:
            messagebox.showinfo(
                "Deleted",
                f"Permanently deleted {len(result.deleted_paths)} item(s).",
                parent=self,
            )

        self.refresh_inspection()


def main() -> None:
    app = SshCleanerApp()
    app.mainloop()


if __name__ == "__main__":
    main()
