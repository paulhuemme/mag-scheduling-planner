"""Build a clean source folder/ZIP from an explicit allowlist, never from live data."""
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

SOURCE_FOLDERS = ('accounts', 'events', 'pilots', 'planner', 'static', 'templates', 'tests', 'scripts')
ROOT_FILES = ('manage.py', 'requirements.txt', 'README.md', 'GITHUB_UPLOAD.md', '.gitignore', '.gitattributes',
              '.env.example', 'Setup-Local.ps1', 'Start-Local.ps1')
EXTENSIONS = {'.py', '.html', '.css', '.js', '.cjs', '.md', '.svg', '.png', '.jpg', '.jpeg', '.webp', '.ico', '.woff', '.woff2', '.ttf'}
SKIP_PARTS = {'__pycache__', '.venv', 'venv', 'env', '.git', '.codex', '.aws', 'backups', 'dist', 'node_modules', 'media', 'staticfiles'}


def source_files(root):
    for name in ROOT_FILES:
        path = root / name
        if not path.is_file() or path.is_symlink():
            raise RuntimeError(f'Missing or unsafe required sharing file: {name}')
        yield path
    for folder in SOURCE_FOLDERS:
        for path in sorted((root / folder).rglob('*')):
            relative = path.relative_to(root)
            if path.is_symlink() or any(part in SKIP_PARTS or part.startswith('.env') for part in relative.parts):
                continue
            if path.is_file() and path.suffix.lower() in EXTENSIONS and path.resolve().is_relative_to(root.resolve()):
                yield path


def main():
    root = Path(__file__).resolve().parent.parent
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    name = f'planner-github-ready-{stamp}'
    folder = root / 'dist' / name
    folder.mkdir(parents=True, exist_ok=False)
    files = list(source_files(root))
    for source in files:
        destination = folder / source.relative_to(root)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    archive = folder.with_suffix('.zip')
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as output:
        for source in files:
            relative = source.relative_to(root)
            output.write(folder / relative, str(Path(name) / relative))
    print(f'Clean folder: {folder}')
    print(f'Sharing ZIP: {archive}')
    print(f'Included {len(files)} source files; local settings and data excluded.')


if __name__ == '__main__':
    main()
