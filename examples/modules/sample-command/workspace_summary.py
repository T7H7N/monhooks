from pathlib import Path


modules = sorted(path.name for path in Path.cwd().parent.iterdir() if path.is_dir())
print(f"Module folders: {', '.join(modules)}")
print("Workspace summary: sample command completed.")
