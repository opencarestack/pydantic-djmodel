"""Test package discovery and relationship inference for Pydantic schemas."""

from importlib import import_module
from pathlib import Path

import pytest

from django.db import models
from django.test.utils import isolate_apps
from pydantic.fields import FieldInfo
from pydantic_djmodel import register


def test_discover_and_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Discover related schemas and skip excluded classes and subpackages."""
    package = tmp_path / 'registry_example'
    package.mkdir()
    (package / '__init__.py').write_text(
        'from __future__ import annotations\n'
        'from pydantic import BaseModel\n'
        'class Owner(BaseModel):\n'
        '    id: str\n'
        '    group: Group | None = None\n',
        encoding='utf-8',
    )
    (package / 'groups.py').write_text(
        'from __future__ import annotations\n'
        'from pydantic import BaseModel\n'
        'class Attachment(BaseModel):\n'
        '    location: str\n'
        'class Note(BaseModel):\n'
        '    text: str\n'
        'class Group(BaseModel):\n'
        '    owner: Owner | None\n'
        '    members: list[Owner]\n'
        '    attachment: Attachment | None = None\n'
        '    note: Note | None = None\n',
        encoding='utf-8',
    )
    excluded = package / 'excluded'
    excluded.mkdir()
    (excluded / '__init__.py').write_text(
        'raise AssertionError("Discovery imported an excluded package")\n',
        encoding='utf-8',
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    with isolate_apps('tests') as isolated:
        generated = register(
            ['registry_example', 'registry_example.excluded.child'],
            'tests.models',
            exclude=[
                'registry_example.excluded',
                'registry_example.groups.Attachment',
                'Note',
            ],
        )
        assert set(generated) == {'Owner', 'Group'}
        assert generated['Group'] is isolated.get_model('tests', 'Group')
        group_fields = generated['Group']._meta
        owner_fields = generated['Owner']._meta
        assert isinstance(
            owner_fields.get_field('pydantic_id'), models.CharField
        )
        assert (
            owner_fields.get_field('group').related_model is generated['Group']
        )
        owner = group_fields.get_field('owner')
        assert isinstance(owner, models.ForeignKey)
        assert owner.related_model is generated['Owner']
        assert owner.null
        members = group_fields.get_field('members')
        assert isinstance(members, models.ManyToManyField)
        assert members.related_model is generated['Owner']
        assert isinstance(
            group_fields.get_field('attachment'), models.JSONField
        )
        assert isinstance(group_fields.get_field('note'), models.JSONField)


def test_select_schema_hierarchy_and_resolve_references(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Select a version by import path and interpret caller-owned metadata."""
    package = tmp_path / 'billing'
    package.mkdir()
    (package / '__init__.py').touch()
    version = package / 'v2'
    version.mkdir()
    (version / '__init__.py').write_text(
        'from pydantic import BaseModel, Field\n'
        'class Entity(BaseModel): pass\n'
        'class Account(Entity): pass\n'
        'class Address(BaseModel): city: str\n'
        'class Invoice(Entity):\n'
        '    address: Address\n'
        '    account: str = Field(json_schema_extra={"link": "Account"})\n',
        encoding='utf-8',
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    with isolate_apps('tests'):
        unfiltered = register('billing', 'tests.models')
        assert set(unfiltered) == {
            'V2Entity',
            'V2Account',
            'V2Address',
            'V2Invoice',
        }
        assert isinstance(
            unfiltered['V2Invoice']._meta.get_field('account'),
            models.CharField,
        )

    def resolve_link(field: FieldInfo, annotation: object) -> str | None:
        metadata = field.json_schema_extra
        if annotation is str and isinstance(metadata, dict):
            name = metadata.get('link')
            if isinstance(name, str):
                return name
        return None

    with isolate_apps('tests'):
        selected = register(
            'billing.v2',
            'tests.models',
            base_model=import_module('billing.v2').Entity,
            exclude='Entity',
            resolve_reference=resolve_link,
        )
        assert set(selected) == {'Account', 'Invoice'}
        fields = selected['Invoice']._meta
        assert fields.get_field('account').related_model is selected['Account']
        assert isinstance(fields.get_field('address'), models.JSONField)
