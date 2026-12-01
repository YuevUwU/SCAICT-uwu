"""ActiveValue: A state-distinguishing variants for `*RecordPatch`"""

from __future__ import annotations

import dataclasses
import typing

import cog.core.sql_type_ext

_PV = typing.TypeVar("_PV", bound=cog.core.sql_type_ext.MySQLConvertiblePrimaryTypeExt)
_V = typing.TypeVar("_V", bound=cog.core.sql_type_ext.MySQLConvertibleTypeExt)

# Design primarily draws from SeaORM
# Refer to https://docs.rs/sea-orm/2.0.4/sea_orm/entity/enum.ActiveValue.html


# XXX: Since 3.9+, typing.Set can be directly write as set.
#   It is rare for names to be duplicated.
@dataclasses.dataclass(frozen=True)
class Set(typing.Generic[_V]):
    """Submit to the database explicitly by the application with an value"""

    value: _V


@dataclasses.dataclass(frozen=True)
class Unchanged(typing.Generic[_V]):
    """An existing, unchanged value from the database"""

    value: _V


# XXX: Sentinel may not suitable in match..case (See UserRecord.from_sql)
#   But dataclass in UserRecord Patch default value will be blamed with RUF009 (function-call-in-dataclass-default-argument)
#   Actually we only want to compare variants by class/type
#   Enum singleton...hmmm...
# Omitted = typing_extensions.Sentinel("Omitted")
@dataclasses.dataclass(frozen=True)
class Omitted:
    """Never submit to the database"""


# TODO: Default variant may be useful for auto-increment type
ActivePrimaryValue: typing.TypeAlias = Set[_PV] | Unchanged[_PV]
ActiveValue: typing.TypeAlias = Set[_V] | Unchanged[_V] | Omitted
