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


# You can't do this. We hope ActiveValue have generic type.
# class ActiveValue(typing.Generic[_VE]):
#     @dataclasses.dataclass(frozen=True)
#     class Set:
#         value: _VE

#     @dataclasses.dataclass(frozen=True)
#     class Unchanged:
#         value: _VE

#     @dataclasses.dataclass(frozen=True)
#     class Omitted: ...

# May be better to use enum...

# XXX: Temporarily not find more advantage about type safety to use invariant in Set and Unchanged
#   We allowed user to input CommaFreeStrSet as str
#   The decision is related to map_ext_to_orig()
_VE_co = typing.TypeVar(
    "_VE_co",
    bound=cog.core.sql_type_ext.MySQLConvertibleTypeExt,
    covariant=True,
)


# XXX: Since 3.9+, typing.Set can be directly write as set.
#   It is rare for names to be duplicated.
@dataclasses.dataclass(frozen=True)
class Set(typing.Generic[_VE_co]):
    """Submit to the database explicitly by the application with an value"""

    value: _VE_co


@dataclasses.dataclass(frozen=True)
class Unchanged(typing.Generic[_VE_co]):
    """An existing, unchanged value from the database"""

    value: _VE_co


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
def map_ext_to_orig(
    ext: Omitted,
) -> Omitted: ...


@typing.overload
def map_ext_to_orig(
    ext: Set[cog.core.sql_type_ext.CommaFreeStrSet],
) -> Set[str]: ...


@typing.overload
def map_ext_to_orig(
    ext: Unchanged[cog.core.sql_type_ext.CommaFreeStrSet],
) -> Unchanged[str]: ...


@typing.overload
def map_ext_to_orig(
    ext: Set[_PV],
) -> Set[_PV]: ...


@typing.overload
def map_ext_to_orig(
    ext: Unchanged[_PV],
) -> Unchanged[_PV]: ...


@typing.overload
def map_ext_to_orig(
    ext: Set[cog.core.sql_type_ext.MySQLConvertiblePrimaryTypeExt],
) -> Set[cog.core.sql_type_ext.MySQLConvertiblePrimaryType]: ...


@typing.overload
def map_ext_to_orig(
    ext: Unchanged[cog.core.sql_type_ext.MySQLConvertiblePrimaryTypeExt],
) -> Unchanged[cog.core.sql_type_ext.MySQLConvertiblePrimaryType]: ...


@typing.overload
def map_ext_to_orig(
    ext: Set[_V],
) -> Set[_V]: ...


@typing.overload
def map_ext_to_orig(
    ext: Unchanged[_V],
) -> Unchanged[_V]: ...


@typing.overload
def map_ext_to_orig(
    ext: Set[cog.core.sql_type_ext.MySQLConvertibleTypeExt],
) -> Set[mysql.connector.types.MySQLConvertibleType]: ...


@typing.overload
def map_ext_to_orig(
    ext: Unchanged[cog.core.sql_type_ext.MySQLConvertibleTypeExt],
) -> Unchanged[mysql.connector.types.MySQLConvertibleType]: ...


def map_ext_to_orig(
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
            return ext
