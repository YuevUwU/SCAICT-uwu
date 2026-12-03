import inspect
import re
import unittest
from dataclasses import MISSING, dataclass, fields, is_dataclass
from typing import (
    Generic,
    TypeVar,
    get_args,
    get_origin,
    get_type_hints,
)

from typing_extensions import get_original_bases

import cog.core.sql_abstract_v2 as mod
import cog.core.sql_active_value as mod_active

RE_MODEL = r"(?P<name>(?P<prefix>.+)Model)"
RE_RECORD = r"(?P<name>(?P<prefix>.+)Record)"
RE_RECORD_PATCH = r"(?P<name>(?P<prefix>.+)RecordPatch)"

_T = TypeVar("_T")


class TestDynamicTypeSpecChecking(unittest.TestCase):
    # pylint: disable=protected-access

    @classmethod
    def setUpClass(cls) -> None:
        class StrictSet(set[_T], Generic[_T]):
            def add_strict(self, item: _T):
                if item in self:
                    raise ValueError(f"{item!r} already exists in the set")
                return super().add(item)

        @dataclass(frozen=True)
        class Match:
            name: str
            prefix: str
            obj: type

            def __post_init__(self) -> None:
                assert isinstance(self.name, str)
                assert isinstance(self.prefix, str)
                assert inspect.isclass(self.obj)

        members = inspect.getmembers(mod)
        cls._models: StrictSet[Match] = StrictSet()
        cls._records: StrictSet[Match] = StrictSet()
        cls._record_patches: StrictSet[Match] = StrictSet()
        for name, obj in members:
            if match := re.fullmatch(RE_MODEL, name):
                cls._models.add_strict(Match(**match.groupdict(), obj=obj))
            if match := re.fullmatch(RE_RECORD, name):
                cls._records.add_strict(Match(**match.groupdict(), obj=obj))
            if match := re.fullmatch(RE_RECORD_PATCH, name):
                cls._record_patches.add_strict(Match(**match.groupdict(), obj=obj))
        cls._all_prefix: set[str] = {
            match.prefix
            for matches in (cls._models, cls._records, cls._record_patches)
            for match in matches
        }
        assert cls._all_prefix, "No matched prefixes"
        cls._common_prefix: set[str] = set.intersection(
            *(
                {match.prefix for match in matches}
                for matches in (cls._models, cls._records, cls._record_patches)
            )
        )

    def test_each_prefix_has_model_record_patch(self):
        self.assertSetEqual(self._common_prefix, self._all_prefix)

    def test_model_record_patch_have_same_field_and_type_and_is_primary_key_field_exists(
        self,
    ):
        # TODO: Split to subtest
        # TODO: Split different cases
        # TODO: Haven't reviewed by AI
        for prefix in self._common_prefix:
            # TODO: use obj returned from inspect.getmembers, or use dir() for name only and use fullname instead
            #   Requiring to refactor all_prefix and common_prefix
            #   This is for no fail fast, common prefix will still check inconsistent field
            model: type[mod.Model] = getattr(mod, f"{prefix}Model")
            record: type[mod.Record[mod.Model]] = getattr(mod, f"{prefix}Record")
            patch: type[mod.RecordPatch[mod.Model]] = getattr(
                mod, f"{prefix}RecordPatch"
            )

            # They should be immutable/read-only
            self.assertTrue(is_dataclass(model), f"{prefix=}")
            self.assertTrue(is_dataclass(record), f"{prefix=}")

            # XXX: No safe wrapper found currently
            #   _DataclassParams(init=True,repr=True,eq=True,order=False,unsafe_hash=False,frozen=True)
            self.assertTrue(getattr(model, "__dataclass_params__").frozen, f"{prefix=}")
            self.assertTrue(
                getattr(record, "__dataclass_params__").frozen, f"{prefix=}"
            )

            self.assertIsInstance(model, mod.Model, f"{prefix=}")
            self.assertTrue(
                issubclass(
                    record, mod.Record
                ),  # pyright: ignore[reportUnnecessaryIsInstance]
                f"{prefix=}",
            )
            self.assertTrue(
                issubclass(
                    patch, mod.RecordPatch
                ),  # pyright: ignore[reportUnnecessaryIsInstance]
                f"{prefix=}",
            )

            # class UserRecord(Record[UserModel])
            # Inherit from *Model is optional, as long as they have the same spec
            self.assertIs(
                next(
                    get_args(base)[0]
                    for base in get_original_bases(record)
                    if get_origin(base) is mod.Record
                ),
                model,
            )

            # class UserRecordPatch(RecordPatch[UserModel])
            self.assertIs(
                next(
                    get_args(base)[0]
                    for base in get_original_bases(patch)
                    if get_origin(base) is mod.RecordPatch
                ),
                model,
            )

            # Same field name
            self.assertSetEqual(
                {f.name for f in fields(model)},
                {f.name for f in fields(record)},
                f"{prefix=}",
            )
            self.assertSetEqual(
                {f.name for f in fields(record)},
                {f.name for f in fields(patch)},
                f"{prefix=}",
            )

            self.assertIn(
                model._primary_key, [f.name for f in fields(model)], f"{prefix=}"
            )
            self.assertEqual(record._primary_key, model._primary_key, f"{prefix=}")
            self.assertEqual(record._table_name, model._table_name, f"{prefix=}")

            model_member_types = get_type_hints(model)
            record_member_types = get_type_hints(record)
            patch_member_types = get_type_hints(patch)
            model_fields = fields(model)
            patch_fields = fields(patch)
            for f in model_fields:
                self.assertEqual(
                    model_member_types[f.name],
                    record_member_types[f.name],
                    f"{prefix=},{f.name=}",
                )
            for f in patch_fields:
                if f.name == model._primary_key:
                    self.assertEqual(
                        patch_member_types[f.name],
                        mod_active.ActivePrimaryValueExt[record_member_types[f.name]],
                        f"{prefix=},{f.name=}",
                    )
                    self.assertIs(f.default, MISSING, f"{prefix=}")
                else:
                    self.assertEqual(
                        patch_member_types[f.name],
                        mod_active.ActiveValueExt[record_member_types[f.name]],
                        f"{prefix=},{f.name=}",
                    )
                    self.assertEqual(
                        f.default_factory, mod_active.Omitted, f"{prefix=}"
                    )
