# SSH Directory Cleaner

A quick Linux desktop GUI application (built with Python + Tkinter) to inspect and permanently delete `~/.ssh` or any particular SSH directory—or specific keys, configs, and subdirectories inside it.

## Features

- **Default or Custom Directory**: Inspect `~/.ssh` with one click, type any path, or browse for a particular SSH directory.
- **Selective or Full Deletion**:
  - **Delete Entire Directory Permanently**: Permanently removes the entire selected directory and all contents (`shutil.rmtree`, bypassing Trash).
  - **Delete Selected Items**: Pick specific keys, config files, or subdirectories to permanently delete while keeping the rest.
- **Safety Guardrails**:
  - Blocks deletion of protected system directories (`/`, `/home`, `/etc`, etc.), your home directory (`$HOME`), and symlink targets.
  - Shows a confirmation modal with item counts and sizes before deleting.
  - Requires typing `DELETE` if the target folder is not named `.ssh`.
  - Handles read-only key permissions (`0400`) cleanly.

## Run

```bash
python3 /home/blackbox/.gemini/antigravity/scratch/ssh-cleaner/ssh_cleaner.py
```

## Optional: Add Desktop / App Menu Shortcut

To add it to your desktop or application launcher:

```bash
cp /home/blackbox/.gemini/antigravity/scratch/ssh-cleaner/ssh-cleaner.desktop ~/.local/share/applications/
# Or for a Desktop icon:
cp /home/blackbox/.gemini/antigravity/scratch/ssh-cleaner/ssh-cleaner.desktop ~/Desktop/
chmod +x ~/Desktop/ssh-cleaner.desktop
```

## Run Tests

```bash
cd /home/blackbox/.gemini/antigravity/scratch/ssh-cleaner
python3 -m unittest discover -s tests -v
```
