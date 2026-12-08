"""Test package discovery and relationship inference for Pydantic schemas."""

from importlib import import_module
from pathlib import Path
from textwrap import dedent

import pytest

from django.db import models
from django.test.utils import isolate_apps
from pydantic.fields import FieldInfo
from pydantic_djmodel import register
from pydantic_djmodel.registry import ModelRegistry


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
            resolve_reference=resolve_link,
        )
        assert set(selected) == {'Account', 'Invoice'}
        fields = selected['Invoice']._meta
        assert fields.get_field('account').related_model is selected['Account']
        assert isinstance(fields.get_field('address'), models.JSONField)


def test_local_definitions_and_explicit_exports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A wildcard import only contributes models the consumer re-exports."""
    (tmp_path / 'upstream_schemas.py').write_text(
        dedent("""
            from pydantic import BaseModel
            class Parent(BaseModel): pass
            class Shared(BaseModel): pass
            __all__ = ['Shared', 'Parent']
        """),
        encoding='utf-8',
    )
    (tmp_path / 'invoice_schemas.py').write_text(
        dedent("""
            from abc import ABC, abstractmethod
            from typing import Generic, TypeVar
            from pydantic import BaseModel, RootModel
            from upstream_schemas import *

            T = TypeVar('T')
            U = TypeVar('U')
            class Template(BaseModel, Generic[T, U]):
                item: T
            PartlyBound = Template[int, U]
            class Abstract(Parent, ABC):
                @abstractmethod
                def describe(self): ...
            class _Helper(Parent): pass
            class Invoice(Parent):
                owner: Shared
            class PaidInvoice(Invoice): pass
            class Receipt(Parent): pass
            SharedAlias = Shared
        """),
        encoding='utf-8',
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    module = import_module('invoice_schemas')
    with isolate_apps('tests'):
        generated = register('invoice_schemas', 'tests.models')
        assert set(generated) == {'Invoice', 'PaidInvoice', 'Receipt'}
        owner = generated['Invoice']._meta.get_field('owner')
        assert isinstance(owner, models.JSONField)

    monkeypatch.setattr(
        module,
        '__all__',
        [
            'Invoice',
            'SharedAlias',
            'Abstract',
            'Template',
            'PartlyBound',
            'BaseModel',
            'RootModel',
        ],
        raising=False,
    )
    with isolate_apps('tests'):
        generated = register('invoice_schemas', 'tests.models')
        assert set(generated) == {'Invoice', 'Shared'}
        owner = generated['Invoice']._meta.get_field('owner')
        assert owner.related_model is generated['Shared']

    for exclusion in (
        'upstream_schemas',
        'upstream_schemas.Shared',
        'invoice_schemas.SharedAlias',
        'Shared',
    ):
        found = ModelRegistry().discover('invoice_schemas', exclude=exclusion)
        assert list(found.schemas.values()) == [module.Invoice]

    monkeypatch.setattr(module, '__all__', ())
    assert ModelRegistry().discover('invoice_schemas').schemas == {}


def test_package_reexports_preserve_model_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the table and relationship target when a model is re-exported."""
    package = tmp_path / 'catalog_schemas'
    version = package / 'v2'
    version.mkdir(parents=True)
    (version / '__init__.py').write_text(
        'from pydantic import BaseModel\nclass Product(BaseModel): pass\n',
        encoding='utf-8',
    )
    (package / '__init__.py').write_text(
        'from .v2 import Product as PublicProduct\n'
        'Alias = PublicProduct\n'
        "__all__ = ['PublicProduct', 'Alias', 'orders']\n",
        encoding='utf-8',
    )
    (package / 'orders.py').write_text(
        'from pydantic import BaseModel\nfrom .v2 import Product\n'
        'class Order(BaseModel):\n    item: Product\n',
        encoding='utf-8',
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    registry = ModelRegistry().discover('catalog_schemas')
    assert set(registry.schemas) == {
        'catalog_schemas.v2.Product',
        'catalog_schemas.orders.Order',
    }
    with isolate_apps('tests'):
        generated = registry.build('tests.models')
        assert set(generated) == {'V2Product', 'Order'}
        assert generated['V2Product']._meta.db_table == 'tests_v2product'
        item = generated['Order']._meta.get_field('item')
        assert item.related_model is generated['V2Product']
