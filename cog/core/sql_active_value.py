"""ActiveValue: A state-distinguishing variants for `*RecordPatch`"""

from __future__ import annotations

import dataclasses
import typing

import mysql.connector.types

import cog.core.sql_type_ext

_PVE = typing.TypeVar(
    "_PVE", bound=cog.core.sql_type_ext.MySQLConvertiblePrimaryTypeExt
)
_PV = typing.TypeVar("_PV", bound=cog.core.sql_type_ext.MySQLConvertiblePrimaryType)
_VE = typing.TypeVar("_VE", bound=cog.core.sql_type_ext.MySQLConvertibleTypeExt)
_V = typing.TypeVar("_V", bound=mysql.connector.types.MySQLConvertibleType)

# Design primarily draws from SeaORM
# Refer to https://docs.rs/sea-orm/2.0.4/sea_orm/entity/enum.ActiveValue.html


# XXX: Since 3.9+, typing.Set can be directly write as set.
#   It is rare for names to be duplicated.
@dataclasses.dataclass(frozen=True)
class Set(typing.Generic[_VE]):
    """Submit to the database explicitly by the application with an value"""

    value: _VE


@dataclasses.dataclass(frozen=True)
class Unchanged(typing.Generic[_VE]):
    """An existing, unchanged value from the database"""

    value: _VE


# XXX: Sentinel may not suitable in match..case (See UserRecord.from_sql)
#   But dataclass in UserRecord Patch default value will be blamed with RUF009 (function-call-in-dataclass-default-argument)
#   Actually we only want to compare variants by class/type
#   Enum singleton...hmmm...
# Omitted = typing_extensions.Sentinel("Omitted")
@dataclasses.dataclass(frozen=True)
class Omitted:
    """Never submit to the database"""


# TODO: Default variant may be useful for auto-increment type
ActivePrimaryValueExt: typing.TypeAlias = Set[_PVE] | Unchanged[_PVE]
ActivePrimaryValue: typing.TypeAlias = Set[_PV] | Unchanged[_PV]
ActiveValueExt: typing.TypeAlias = Set[_VE] | Unchanged[_VE] | Omitted
ActiveValue: typing.TypeAlias = Set[_V] | Unchanged[_V] | Omitted


@typing.overload
def ext_to_orig(
    ext: ActivePrimaryValueExt[cog.core.sql_type_ext.MySQLConvertiblePrimaryTypeExt],
) -> ActivePrimaryValue[cog.core.sql_type_ext.MySQLConvertiblePrimaryType]: ...


@typing.overload
def ext_to_orig(
    ext: ActiveValueExt[cog.core.sql_type_ext.MySQLConvertibleTypeExt],
) -> ActiveValue[mysql.connector.types.MySQLConvertibleType]: ...


def ext_to_orig(
    ext: (
        ActivePrimaryValueExt[cog.core.sql_type_ext.MySQLConvertiblePrimaryTypeExt]
        | ActiveValueExt[cog.core.sql_type_ext.MySQLConvertibleTypeExt]
    ),
) -> (
    ActivePrimaryValue[cog.core.sql_type_ext.MySQLConvertiblePrimaryType]
    | ActiveValue[mysql.connector.types.MySQLConvertibleType]
):

    match ext:
        case Set(v):
            return Set(cog.core.sql_type_ext.ext_to_orig(v))
        case Unchanged(v):
            return Unchanged(cog.core.sql_type_ext.ext_to_orig(v))
        case Omitted():
            return Omitted()
