# Currently the database column naming is a mess,\
# let's keep that mess for now and probably fix them later.

# Minimal Python Version: 3.11
# Design primarily draws from SeaORM
# Refer to https://www.sea-ql.org/SeaORM/docs/basic-crud/active-model/

from __future__ import annotations

import collections
import collections.abc
import dataclasses
import datetime
import typing

import mysql.connector.cursor_cext
import mysql.connector.types
import typing_extensions

# After weighing convenience against potential namespace pollution, consider re-exporting them via `__all__`
from cog.core.sql_active_value import (
    ActivePrimaryValue,
    ActiveValue,
    Omitted,
    Set,
    Unchanged,
)
from cog.core.sql_type_ext import (
    CommaFreeStrSet,
    MySQLConvertiblePrimaryType,
    MySQLConvertibleTypeExt,
)

if typing.TYPE_CHECKING:
    import _typeshed  # https://github.com/python/typeshed/blob/main/stdlib/_typeshed/README.md

# Restrict for `from package import *`
__all__ = [
    "UserRecord",
    "UserRecordPatch",
    "fetch_exactly_one_by_primary_key",
    "upsert",
]


def fetch_exactly_one_by_primary_key(
    # XXX: Consider redesigning autocommit verification or not
    #   This will pollute all its user, and there may be other scenerio will break the guarantee.
    connection: mysql.connector.connection_cext.CMySQLConnection,
    cursor: mysql.connector.cursor_cext.CMySQLCursor,
    table: str,
    prim_name: str,
    prim_value: MySQLConvertiblePrimaryType,
    *,
    lock_for_update: bool,
) -> dict[str, mysql.connector.types.RowItemType] | None:
    query = f"SELECT * FROM `{table}` WHERE `{prim_name}` = %s"
    if lock_for_update:
        if connection.autocommit:
            raise RuntimeError(
                "When autocommit is enabled, it may not guarantee that row lock can prevent most of race condition"
            )
        query += " FOR UPDATE"
    cursor.execute(query, (prim_value,))

    # CMySQLCursor 預設是非 buffered cursor。fetchmany(2) 只讀取兩筆，不保證已經消耗完整個結果集。
    # 假如查詢意外返回三筆以上資料，程式直接丟出例外後，cursor 可能仍有未讀結果。後續重用同一個 cursor 時，可能遇到 MySQL Connector 的 Unread result found。
    # result = cursor.fetchmany(2)
    result = cursor.fetchall()

    if len(result) == 0:
        return None

    if len(result) != 1:
        raise ValueError("Result have multiple rows.")

    row = result[0]
    field_names = cursor.column_names

    return dict(zip(field_names, row))


# Equivalent to cog.core.sql.write
def upsert(
    cursor: mysql.connector.cursor_cext.CMySQLCursor,
    table: str,
    prim_name: str,
    prim_value: MySQLConvertiblePrimaryType,
    col_kv: dict[str, Set[MySQLConvertibleTypeExt]],
) -> None:
    col_kv = dict(col_kv)  # we will pop it
    if prim_name in col_kv and col_kv.pop(prim_name).value != prim_value:
        raise ValueError("Provided a primary key and value twice, with ambiguity")
    if not col_kv:
        raise ValueError(
            f"What to update if no non-primary field is provided (Primary: {prim_name!r}={prim_value!r})"
        )
    # XXX: Actually we may able to use .keys() and .values() in 3.7+
    items: list[tuple[str, mysql.connector.types.MySQLConvertibleType]] = [
        (
            k,
            (
                v.value
                if not isinstance(v.value, CommaFreeStrSet)
                else v.value.to_mysql_value()
            ),
        )
        for (k, v) in col_kv.items()
    ]
    keys: tuple[str, ...]
    vals: tuple[mysql.connector.types.MySQLConvertibleType, ...]
    keys, vals = zip(*items, strict=True)
    keys_s = ",".join(f"`{k}`" for k in keys)
    upd_s = ",".join(f"{k}=%s" for k, _ in items)
    # XXX: What if identifier itself have backtick?
    # XXX: In general, you should try to avoid using an ON DUPLICATE KEY UPDATE clause on tables with **multiple unique indexes**. 
    #   https://dev.mysql.com/doc/refman/8.0/en/insert-on-duplicate.html
    #   Required to evaluate some unexpected traps
    sql = f"""
    INSERT INTO `{table}` (`{prim_name}`, {keys_s})
    VALUES ({",".join(["%s"] * (1 + len(vals)))})
    ON DUPLICATE KEY UPDATE
        {upd_s}
    """
    cursor.execute(sql, (prim_value,) + vals + vals)


GenT = typing.TypeVar("GenT")
Gen: typing.TypeAlias = collections.abc.Generator[GenT, None, None]


# FIXME: typing.Any here, all usage are Any
def _iter_fields(
    dataclass_obj: _typeshed.DataclassInstance,
) -> Gen[tuple[str, typing.Any]]:
    """Lazily yield (name, value) pairs for a dataclass instance's fields.

    Why use this over `dataclasses.asdict()` or `vars()`:
    - Avoids `copy.deepcopy()` overhead and preserves nested objects/references as-is.
    - Yields lazily without allocating an intermediate dictionary in memory.
    - Works with `slots=True` dataclasses (unlike `vars()`).
    - Excludes `ClassVar` and `InitVar` attributes via `dataclasses.fields()`.
    """
    if not dataclasses.is_dataclass(dataclass_obj) or isinstance(dataclass_obj, type):
        raise TypeError(
            f"Expected a dataclass instance, got {type(dataclass_obj).__name__}"
        )
    return (
        (f.name, getattr(dataclass_obj, f.name))
        for f in dataclasses.fields(dataclass_obj)
    )


@dataclasses.dataclass(frozen=True)
@typing.runtime_checkable
class Model(typing.Protocol):
    _table_name: typing.ClassVar[str]
    # XXX: These tables have no real primary_key: ctf_history, game
    _primary_key: typing.ClassVar[str]


_M = typing.TypeVar("_M", bound=Model)


@dataclasses.dataclass(frozen=True)
@typing.runtime_checkable
class Record(Model, typing.Protocol[_M]):
    # XXX: For variadic parameters, consider using an Query class
    #   Via `cls, *args: typing.Any, **kwargs: typing.Any`, pylint will argue:
    #     Number of parameters was 3 in 'Record.from_sql' and is now 5 in overriding 'UserRecord.from_sql' method (arguments-differ)
    #     Variadics removed in overriding 'UserRecord.from_sql' method (arguments-differ)
    #   Use specific args and types for now
    @classmethod
    def from_sql(
        cls,
        connection: mysql.connector.connection_cext.CMySQLConnection,
        cursor: mysql.connector.cursor_cext.CMySQLCursor,
        uid: int,
        *,
        lock_for_update: bool = True,
    ) -> typing.Self | None: ...

    def to_patch(self) -> RecordPatch[_M]: ...


@dataclasses.dataclass
@typing.runtime_checkable
class RecordPatch(typing.Protocol[_M]):
    # Note: "ClassVar" type cannot include type variables
    # _record_type: typing.ClassVar[type[Record[_M]]]

    @property
    def _record_type(self) -> type[Record[_M]]: ...

    def upsert_to_sql(self, cursor: mysql.connector.cursor_cext.CMySQLCursor) -> None: ...


@dataclasses.dataclass(frozen=True)
class UserModel(Model):
    # pylint: disable=invalid-name, too-many-instance-attributes
    # TODO: We need something like #[serde(rename = "type")],
    #   if we want to resolve the diagnostic invalid-name.
    #   The field name will directly be used in SQL Statement.
    #   Ask DB Designer and O&M to resolve `too-many-instance-attributes`
    _table_name: typing.ClassVar[str] = "user"
    _primary_key: typing.ClassVar[str] = "uid"
    uid: int
    DCname: str | None
    DCMail: str | None
    githubName: str | None
    githubMail: str | None
    loveuwu: bool
    point: int
    ticket: int
    charge_combo: int
    next_lottery: int
    last_charge: datetime.datetime
    last_comment: datetime.date
    today_comments: int
    admkey: str | None


# A frozen class cannot inherit from a class that is not frozen
@typing.final
@dataclasses.dataclass(frozen=True)
class UserRecord(UserModel, Record[UserModel]):
    @classmethod
    @typing_extensions.override
    def from_sql(
        cls,
        connection: mysql.connector.connection_cext.CMySQLConnection,
        cursor: mysql.connector.cursor_cext.CMySQLCursor,
        uid: int,
        *,
        lock_for_update: bool = True,
    ) -> UserRecord | None:
        data = fetch_exactly_one_by_primary_key(
            connection,
            cursor,
            cls._table_name,
            cls._primary_key,
            uid,
            lock_for_update=lock_for_update,
        )

        if data is None:
            return None

        # FIXME: How to let static type checking pass, tried:
        #   d: dict[str, Set[MySQLConvertibleTypeExt]]
        #   UserRecordPatchDict
        d: dict[str, Set[typing.Any]] = {
            k: Set(v if not isinstance(v, set) else CommaFreeStrSet(v))
            for (k, v) in data.items()
        }

        record = UserRecordPatch(**d)

        for key, val in _iter_fields(record):
            match val:
                case Set(_):
                    pass
                case Omitted():
                    raise RuntimeError(
                        f"SQL is not return all fields, such as the field `{key}`"
                    )
                case _:
                    typing_extensions.assert_never(val)

        return UserRecord(**{k: v.value for k, v in _iter_fields(record)})

    @typing_extensions.override
    def to_patch(self) -> UserRecordPatch:
        # XXX: ChatGPT think this usage of asdict (deepcopy) may be unneccessary cost, but I think it may break mutable container in UserRecord...maybe(?)
        d: dict[str, Unchanged[typing.Any]] = {
            k: Unchanged(v) for k, v in dataclasses.asdict(self).items()
        }
        return UserRecordPatch(**d)


@typing.final
@dataclasses.dataclass
class UserRecordPatch(RecordPatch[UserModel]):
    # pylint: disable=invalid-name, too-many-instance-attributes
    # TODO: `UserRecord` and `UserRecordPatch` should have the same field names but different types;
    #   consider consolidating them.
    uid: ActivePrimaryValue[int]
    DCname: ActiveValue[str | None] = dataclasses.field(default_factory=Omitted)
    DCMail: ActiveValue[str | None] = dataclasses.field(default_factory=Omitted)
    githubName: ActiveValue[str | None] = dataclasses.field(default_factory=Omitted)
    githubMail: ActiveValue[str | None] = dataclasses.field(default_factory=Omitted)
    loveuwu: ActiveValue[bool] = dataclasses.field(default_factory=Omitted)
    point: ActiveValue[int] = dataclasses.field(default_factory=Omitted)
    ticket: ActiveValue[int] = dataclasses.field(default_factory=Omitted)
    charge_combo: ActiveValue[int] = dataclasses.field(default_factory=Omitted)
    next_lottery: ActiveValue[int] = dataclasses.field(default_factory=Omitted)
    last_charge: ActiveValue[datetime.datetime] = dataclasses.field(
        default_factory=Omitted
    )
    last_comment: ActiveValue[datetime.date] = dataclasses.field(
        default_factory=Omitted
    )
    today_comments: ActiveValue[int] = dataclasses.field(default_factory=Omitted)
    admkey: ActiveValue[str | None] = dataclasses.field(default_factory=Omitted)

    @property
    @typing_extensions.override
    def _record_type(self) -> type[Record[UserModel]]:
        return UserRecord

    @typing_extensions.override
    def upsert_to_sql(self, cursor: mysql.connector.cursor_cext.CMySQLCursor) -> None:
        RT = self._record_type
        table_name = (
            RT._table_name  # pyright: ignore[reportPrivateUsage] # pylint: disable=protected-access
        )
        primary_key = (
            RT._primary_key  # pyright: ignore[reportPrivateUsage] # pylint: disable=protected-access
        )
        to_upsert: dict[str, Set[MySQLConvertibleTypeExt]] = {}
        for key, val in _iter_fields(self):
            if key == primary_key:
                continue
            if isinstance(val, Set):
                to_upsert[key] = val
        if not to_upsert:
            return
        upsert(
            cursor,
            table_name,
            primary_key,
            getattr(self, primary_key).value,
            to_upsert,
        )


# This won't resolve the type error in from_sql
# class UserRecordPatchDict(typing.TypedDict, total=False):
#     uid: typing.Required[ActivePrimaryValue[int]]
#     DCname: ActiveValue[str | None]
#     DCMail: ActiveValue[str | None]
#     githubName: ActiveValue[str | None]
#     githubMail: ActiveValue[str | None]
#     loveuwu: ActiveValue[bool]
#     point: ActiveValue[int]
#     ticket: ActiveValue[int]
#     charge_combo: ActiveValue[int]
#     next_lottery: ActiveValue[int]
#     last_charge: ActiveValue[datetime.datetime]
#     last_comment: ActiveValue[datetime.date]
#     today_comments: ActiveValue[int]
#     admkey: ActiveValue[str | None]
