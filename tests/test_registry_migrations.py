"""Verify that Django detects changes made through the public register call."""

import os
import subprocess
import sys

from pathlib import Path


def test_register_detects_schema_changes(tmp_path: Path) -> None:
    """Migrate schema and FHIR relationship changes over existing rows."""
    app = tmp_path / 'clinical_records'
    migrations = app / 'migrations'
    migrations.mkdir(parents=True)
    (app / '__init__.py').touch()
    (migrations / '__init__.py').touch()
    (tmp_path / 'clinical_settings.py').write_text(
        'from tests.settings import DATABASES, DEFAULT_AUTO_FIELD\n'
        'from tests.settings import SECRET_KEY\n'
        'from os import environ\n'
        "INSTALLED_APPS = ['clinical_records']\n"
        "DATABASES['default']['NAME'] = environ['CLINICAL_DATABASE']\n",
        encoding='utf-8',
    )
    packages = [
        'fhir.resources.patient',
        'fhir.resources.organization',
        'clinical_schemas',
    ]
    schemas = tmp_path / 'clinical_schemas.py'
    schema_source = """\
from pydantic import BaseModel
from fhir.resources.organization import Organization
from fhir.resources.patient import Patient

class LegacyTag(BaseModel):
    label: str

class ClinicalNote(BaseModel):
    patient: Patient
"""

    def set_models(*, exclude: str, fields: str) -> None:
        (app / 'models.py').write_text(
            'from pydantic_djmodel import register\n'
            'from tests.fhir_models import r5_reference_target\n'
            f'register({packages!r}, __name__, exclude={exclude!r}, '
            'resolve_reference=r5_reference_target)\n',
            encoding='utf-8',
        )
        schemas.write_text(schema_source + fields, encoding='utf-8')

    def run(script: str, *, database: str = 'clinical.sqlite3') -> None:
        env = os.environ.copy()
        env['DJANGO_SETTINGS_MODULE'] = 'clinical_settings'
        env['CLINICAL_DATABASE'] = database
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        root = str(Path(__file__).resolve().parents[1])
        paths = [root, env['PYTHONPATH']] if env.get('PYTHONPATH') else [root]
        env['PYTHONPATH'] = os.pathsep.join(paths)
        setup = """
import django
from django.apps import apps
from django.core.management import call_command
from django.db import connection, models

django.setup()
app = apps.get_app_config('clinical_records')
Patient = app.get_model('Patient')
Note = app.get_model('ClinicalNote')

def makemigrations(**options):
    call_command('makemigrations', app.label, interactive=False, **options)
"""
        subprocess.run(
            [sys.executable, '-c', setup + script],
            cwd=tmp_path,
            env=env,
            check=True,
        )

    set_models(
        exclude='fhir.resources.organization',
        fields='    summary: str\n    legacy_code: int | None = None\n',
    )
    run("""
makemigrations()
call_command('migrate')
field = Patient._meta.get_field('managing_organization')
assert isinstance(field, models.JSONField)
patient = Patient.objects.create(pydantic_id='patient-1')
Note.objects.create(patient=patient, summary='Existing record')
""")

    set_models(
        exclude='LegacyTag',
        fields=(
            '    summary: str | None = None\n'
            '    reviewers: list[Organization] | None = None\n'
        ),
    )
    run("""
try:
    makemigrations(check=True, dry_run=True)
except SystemExit as error:
    assert error.code == 1
else:
    raise AssertionError('Django missed changes to the registered models')

makemigrations(name='registry_update')
call_command('migrate')
makemigrations(check=True, dry_run=True)
tables = connection.introspection.table_names()
assert 'clinical_records_legacytag' not in tables

note = Note.objects.get(summary='Existing record')
assert note.patient.pydantic_id == 'patient-1'
Organization = app.get_model('Organization')
organization = Organization.objects.create(pk=500, pydantic_id='org-1')
patient = note.patient
patient.managing_organization = organization
patient.save()
note.summary = None
note.save()
note.reviewers.add(organization)
note.refresh_from_db()
assert note.summary is None
assert note.patient.managing_organization == organization
assert list(note.reviewers.all()) == [organization]
""")
    assert (migrations / '0002_registry_update.py').is_file()
    run(
        "call_command('migrate')\nassert Note.objects.count() == 0\n",
        database='clean.sqlite3',
    )
