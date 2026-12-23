"""Exercise schema discovery in a standalone Django project."""

import os
import subprocess
import sys

from pathlib import Path


def test_downstream_migrations(tmp_path: Path) -> None:
    """Change only a Pydantic schema and migrate an existing SQLite row."""
    env = os.environ.copy()
    env.pop('DJANGO_SETTINGS_MODULE', None)
    env.pop('PYTHONPATH', None)

    def run(*args: str) -> None:
        subprocess.run(
            [sys.executable, *args], cwd=tmp_path, env=env, check=True
        )

    run('-m', 'django', 'startproject', 'library', '.')
    run('manage.py', 'startapp', 'records')
    with (tmp_path / 'library' / 'settings.py').open(
        'a', encoding='utf-8'
    ) as settings:
        settings.write("\nINSTALLED_APPS.append('records')\n")

    app = tmp_path / 'records'
    schemas = app / 'schemas.py'
    schemas.write_text(
        'from pydantic import BaseModel\n'
        'class Author(BaseModel):\n'
        '    name: str\n'
        'class Book(BaseModel):\n'
        '    title: str\n'
        '    author: Author\n',
        encoding='utf-8',
    )
    (app / 'models.py').write_text(
        'from pydantic_djmodel import register\n'
        'registered = register("records.schemas", __name__)\n'
        'Author = registered["Author"]\n'
        'Book = registered["Book"]\n',
        encoding='utf-8',
    )
    run('manage.py', 'check')
    run('manage.py', 'makemigrations', 'records', '--noinput')
    run('manage.py', 'migrate', '--noinput')
    run(
        'manage.py',
        'shell',
        '-c',
        'from records import schemas\n'
        'from records.models import Author, Book\n'
        'data = schemas.Book(title="Earthsea", author={"name": "Ursula"})\n'
        'author = Author.objects.create(**data.author.model_dump())\n'
        'Book.objects.create(title=data.title, author=author)',
    )

    with schemas.open('a', encoding='utf-8') as schema:
        schema.write('    tags: list[str] = []\n')
    run('manage.py', 'makemigrations', 'records', '--noinput', '-n', 'tags')
    assert (app / 'migrations' / '0002_tags.py').is_file()
    run('manage.py', 'migrate', '--noinput')
    run('manage.py', 'makemigrations', '--check', '--dry-run')
    run(
        'manage.py',
        'shell',
        '-c',
        'from records.models import Book\n'
        'book = Book.objects.get(title="Earthsea")\n'
        'assert book.author.name == "Ursula"\n'
        'assert book.tags == []\n'
        'book.tags.append("fantasy")\n'
        'book.save()\n'
        'book.refresh_from_db()\n'
        'assert book.tags == ["fantasy"]',
    )
