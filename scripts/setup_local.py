"""Create private development settings without overwriting an existing .env."""
import secrets
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent.parent
    target = root / '.env'
    if target.exists():
        print('Existing .env kept.')
        return
    text = (root / '.env.example').read_text(encoding='utf-8')
    text = text.replace('replace-this-with-a-generated-key', secrets.token_urlsafe(64))
    # Exclusive creation prevents an accidental overwrite on a repeated setup.
    with target.open('x', encoding='utf-8') as output:
        output.write(text)
    print('Created private .env with a unique Django secret key.')


if __name__ == '__main__':
    main()
