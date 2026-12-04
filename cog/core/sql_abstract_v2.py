# Currently the database column naming is a mess,\
# let's keep that mess for now and probably fix them later.

# Minimal Python Version: 3.11
# Design primarily draws from SeaORM
# Refer to https://www.sea-ql.org/SeaORM/docs/basic-crud/active-model/

from __future__ import annotations

import abc
import collections
import collections.abc
import dataclasses
import datetime
import enum
import typing

import mysql.connector.cursor_cext
import mysql.connector.types
import typing_extensions

import cog.core.sql_active_value
import cog.core.sql_type_ext

# After weighing convenience against potential namespace pollution, consider re-exporting them via `__all__`
from cog.core.sql_active_value import (
    ActivePrimaryValue,
    ActivePrimaryValueExt,
    ActiveValueExt,
    Omitted,
    Set,
    Unchanged,
)
from cog.core.sql_type_ext import (
    CommaFreeStrSet,
    MySQLConvertiblePrimaryType,
    MySQLConvertiblePrimaryTypeExt,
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


@typing.overload
def fetch_exactly_one_by_primary_key(
    # XXX: if you really send, I don't care
    connection: None | mysql.connector.connection_cext.CMySQLConnection,
    cursor: mysql.connector.cursor_cext.CMySQLCursor,
    table: str,
    prim_name: str,
    prim_value: MySQLConvertiblePrimaryType,
    *,
    lock_for_update: typing.Literal[False],
) -> dict[str, mysql.connector.types.RowItemType] | None: ...


@typing.overload
def fetch_exactly_one_by_primary_key(
    connection: mysql.connector.connection_cext.CMySQLConnection,
    cursor: mysql.connector.cursor_cext.CMySQLCursor,
    table: str,
    prim_name: str,
    prim_value: MySQLConvertiblePrimaryType,
    *,
    lock_for_update: typing.Literal[True],
) -> dict[str, mysql.connector.types.RowItemType] | None: ...


def fetch_exactly_one_by_primary_key(
    # XXX: Consider redesigning autocommit verification or not
    #   This will pollute all its user, and there may be other scenerio will break the guarantee.
    connection: mysql.connector.connection_cext.CMySQLConnection | None,
    cursor: mysql.connector.cursor_cext.CMySQLCursor,
    table: str,
    prim_name: str,
    prim_value: MySQLConvertiblePrimaryType,
    *,
    lock_for_update: bool,
) -> dict[str, mysql.connector.types.RowItemType] | None:
    query = f"SELECT * FROM `{table}` WHERE `{prim_name}` = %s"
    if lock_for_update:
        if connection is None:
            raise TypeError("connection is required when lock_for_update is True")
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


class UpsertOneStatus(enum.Enum):
    INSERTED = 1
    UPDATED = 2
    UNCHANGED = 0
    INSERTED_OR_UNCHANGED = -1

    @classmethod
    def from_affected_rows(
        cls,
        connection: mysql.connector.connection_cext.CMySQLConnection,
        cursor: mysql.connector.cursor_cext.CMySQLCursor,
    ):
        match cursor.rowcount:
            case 0:
                return cls.UNCHANGED
            case 1 if bool(
                connection.client_flags
                & mysql.connector.constants.ClientFlag.FOUND_ROWS
            ):
                return cls.INSERTED_OR_UNCHANGED
            case 1:
                return cls.INSERTED
            case 2:
                return cls.UPDATED
            case affected_rows:
                raise ValueError(f"Invalid affected_rows: {affected_rows}")


def _insert(
    # XXX: Lazy to write overload
    connection: mysql.connector.connection_cext.CMySQLConnection,
    cursor: mysql.connector.cursor_cext.CMySQLCursor,
    table: str,
    prim_name: str,
    prim_value: MySQLConvertiblePrimaryType,
    col_kv: dict[str, Set[mysql.connector.types.MySQLConvertibleType]],
    *,
    lock_result_for_update: bool,
    or_update: bool,
) -> tuple[dict[str, mysql.connector.types.RowItemType], UpsertOneStatus]:
    col_kv = dict(col_kv)  # we will pop it
    if prim_name in col_kv and col_kv.pop(prim_name).value != prim_value:
        raise ValueError("Provided a primary key and value twice, with ambiguity")
    if not col_kv:
        raise ValueError(
            f"What to update if no non-primary field is provided (Primary: {prim_name!r}={prim_value!r})"
        )
    # XXX: Actually we may able to use .keys() and .values() in 3.7+
    items = [(k, v.value) for (k, v) in col_kv.items()]
    keys: tuple[str, ...]
    vals: tuple[mysql.connector.types.MySQLConvertibleType, ...]
    keys, vals = zip(*items, strict=True)
    keys_s = ",".join(f"`{k}`" for k in keys)
    # XXX: What if identifier itself have backtick?
    sql = f"""
    INSERT INTO `{table}` (`{prim_name}`, {keys_s})
    VALUES ({",".join(["%s"] * (1 + len(vals)))})
    """
    if or_update:
        # XXX: In general, you should try to avoid using an ON DUPLICATE KEY UPDATE clause on tables with **multiple unique indexes**.
        #   https://dev.mysql.com/doc/refman/8.0/en/insert-on-duplicate.html
        #   Required to evaluate some unexpected traps
        upd_s = ",".join(f"{k}=%s" for k, _ in items)
        sql += f"ON DUPLICATE KEY UPDATE {upd_s}"
    cursor.execute(sql, (prim_value,) + vals + vals)

    status = UpsertOneStatus.from_affected_rows(connection, cursor)

    result = fetch_exactly_one_by_primary_key(
        connection,
        cursor,
        table,
        prim_name,
        prim_value,
        lock_for_update=lock_result_for_update,
    )

    assert result is not None

    return (result, status)


def insert(
    connection: mysql.connector.connection_cext.CMySQLConnection,
    cursor: mysql.connector.cursor_cext.CMySQLCursor,
    table: str,
    prim_name: str,
    prim_value: MySQLConvertiblePrimaryType,
    col_kv: dict[str, Set[mysql.connector.types.MySQLConvertibleType]],
    *,
    lock_result_for_update: bool,
) -> tuple[dict[str, mysql.connector.types.RowItemType], UpsertOneStatus]:
    result, status = _insert(
        connection,
        cursor,
        table,
        prim_name,
        prim_value,
        col_kv,
        lock_result_for_update=lock_result_for_update,
        or_update=False,
    )
    assert status is not UpsertOneStatus.UPDATED
    return (result, status)


# Equivalent to cog.core.sql.write
def upsert(
    connection: mysql.connector.connection_cext.CMySQLConnection,
    cursor: mysql.connector.cursor_cext.CMySQLCursor,
    table: str,
    prim_name: str,
    prim_value: MySQLConvertiblePrimaryType,
    col_kv: dict[str, Set[mysql.connector.types.MySQLConvertibleType]],
    *,
    lock_result_for_update: bool,
) -> tuple[dict[str, mysql.connector.types.RowItemType], UpsertOneStatus]:
    return _insert(
        connection,
        cursor,
        table,
        prim_name,
        prim_value,
        col_kv,
        lock_result_for_update=lock_result_for_update,
        or_update=True,
    )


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


_PT = typing.TypeVar("_PT", bound=MySQLConvertiblePrimaryTypeExt)


@dataclasses.dataclass(frozen=True)
@typing.runtime_checkable
class Model(typing.Protocol[_PT]):
    _table_name: typing.ClassVar[str]
    # XXX: These tables have no real primary_key: ctf_history, game
    _primary_key: typing.ClassVar[str]

    def _primary_key_value(self) -> _PT: ...


# Ruff(F821) / Runtime: Undefined name `Record`
_R = typing.TypeVar("_R", bound="Record[typing.Any, typing.Any]")


@dataclasses.dataclass(frozen=True)
# XXX: _R is a Curiously Recurring Template Pattern
#   UserRecord should put itself in _R
#   Not strict but if `_R` is specified as a `Record` type other than itself,
#   it becomes highly inconvenient in other contexts where the return type is permitted to be `typing.Self`.
#
#   This is to make sure it will not be faken with other Record with same Model[_PT]
#
#   Sometimes, typing.Self can't represent it,
#   which will happens in implementation of _patch_type,
#   while pyright said that ` Type parameter "_R@RecordPatch" is invariant, but "UserRecord" is not the same as "Record[int]"`
class Record(Model[_PT], abc.ABC, typing.Generic[_PT, _R]):
    # XXX: For variadic parameters, consider using an Query class
    #   Via `cls, *args: typing.Any, **kwargs: typing.Any`, pylint will argue:
    #     Number of parameters was 3 in 'Record.from_sql' and is now 5 in overriding 'UserRecord.from_sql' method (arguments-differ)
    #     Variadics removed in overriding 'UserRecord.from_sql' method (arguments-differ)
    #   Use specific args and types for now

    @classmethod
    @abc.abstractmethod
    def _patch_type(cls) -> type[RecordPatch[_R, _PT]]: ...

    @classmethod
    def _from_dict_row_item(
        cls, data: dict[str, mysql.connector.types.RowItemType]
    ) -> typing.Self:
        d: dict[str, Unchanged[MySQLConvertibleTypeExt]] = {
            k: Unchanged(v if not isinstance(v, set) else CommaFreeStrSet(v))
            for (k, v) in data.items()
        }

        record = cls._patch_type()(**d)

        for key, val in _iter_fields(record):
            match val:
                case Unchanged(_):
                    pass
                case Omitted():
                    raise RuntimeError(
                        f"SQL is not return all fields, such as the field `{key}`"
                    )
                case _:
                    typing_extensions.assert_never(val)

        return cls(**{k: v.value for k, v in _iter_fields(record)})

    @classmethod
    def _from_sql(
        cls,
        connection: mysql.connector.connection_cext.CMySQLConnection,
        cursor: mysql.connector.cursor_cext.CMySQLCursor,
        primary_key_value: _PT,
        *,
        lock_for_update: bool,
    ) -> typing.Self | None:

        data = fetch_exactly_one_by_primary_key(
            connection,
            cursor,
            cls._table_name,
            cls._primary_key,
            cog.core.sql_type_ext.ext_to_orig(primary_key_value),
            lock_for_update=lock_for_update,
        )

        if data is None:
            return None

        return cls._from_dict_row_item(data)

    @classmethod
    @abc.abstractmethod
    def from_sql(
        cls,
        connection: mysql.connector.connection_cext.CMySQLConnection,
        cursor: mysql.connector.cursor_cext.CMySQLCursor,
        primary_key_value: _PT,
        /,
        *,
        lock_for_update: bool = True,
    ) -> typing.Self | None: ...

    @classmethod
    def _from_sql_or_insert(
        cls,
        connection: mysql.connector.connection_cext.CMySQLConnection,
        cursor: mysql.connector.cursor_cext.CMySQLCursor,
        primary_key_value: _PT,
        *,
        lock_for_update: bool,
    ) -> _R | typing.Self:
        record = cls.from_sql(connection, cursor, primary_key_value)
        if record is not None:
            return record
        patch = cls._patch_type().new_omitted(primary_key_value)
        r = patch.insert_to_sql(
            connection, cursor, lock_result_for_update=lock_for_update
        )
        assert r is not None
        result, _status = r
        return result

    @classmethod
    @abc.abstractmethod
    def from_sql_or_insert(
        cls,
        connection: mysql.connector.connection_cext.CMySQLConnection,
        cursor: mysql.connector.cursor_cext.CMySQLCursor,
        primary_key_value: _PT,
        /,
        *,
        lock_for_update: bool,
    ) -> typing.Self: ...

    def to_patch(self) -> RecordPatch[_R, _PT]:
        # XXX: ChatGPT think this usage of asdict (deepcopy) may be unneccessary cost, but I think it may break mutable container in UserRecord...maybe(?)
        d: dict[str, Unchanged[typing.Any]] = {
            k: Unchanged(v) for k, v in dataclasses.asdict(self).items()
        }
        return self._patch_type()(**d)


@dataclasses.dataclass
class RecordPatch(abc.ABC, typing.Generic[_R, _PT]):
    # Note: "ClassVar" type cannot include type variables
    # _record_type: typing.ClassVar[type[Record[_M]]]

    @classmethod
    @abc.abstractmethod
    def _record_type(cls) -> type[_R]: ...

    @classmethod
    @abc.abstractmethod
    def new_omitted(cls, primary_key_value: _PT, /) -> typing.Self: ...

    def _insert_to_sql(
        self,
        connection: mysql.connector.connection_cext.CMySQLConnection,
        cursor: mysql.connector.cursor_cext.CMySQLCursor,
        *,
        or_update: bool,
        lock_result_for_update: bool,
    ) -> tuple[_R, UpsertOneStatus] | None:
        rt = self._record_type()
        table_name = (
            rt._table_name  # pyright: ignore[reportPrivateUsage] # pylint: disable=protected-access
        )
        primary_key = (
            rt._primary_key  # pyright: ignore[reportPrivateUsage] # pylint: disable=protected-access
        )
        primary_key_value_ext: ActivePrimaryValueExt[_PT] = getattr(self, primary_key)
        primary_key_value: ActivePrimaryValue[MySQLConvertiblePrimaryType] = (
            cog.core.sql_active_value.ext_to_orig(primary_key_value_ext)
        )
        to_upsert: dict[str, Set[mysql.connector.types.MySQLConvertibleType]] = {}
        for key, val in _iter_fields(self):
            if key == primary_key:
                continue
            val: ActiveValueExt[MySQLConvertibleTypeExt]
            if isinstance(val, Set):
                to_upsert[key] = Set(cog.core.sql_type_ext.ext_to_orig(val.value))
        if not to_upsert:
            return None
        insert_or_upsert = upsert if or_update else insert
        result, status = insert_or_upsert(
            connection,
            cursor,
            table_name,
            primary_key,
            primary_key_value.value,
            to_upsert,
            lock_result_for_update=lock_result_for_update,
        )
        return (
            self._record_type()._from_dict_row_item(  # pyright: ignore[reportPrivateUsage] # pylint: disable=protected-access
                result
            ),
            status,
        )

    def insert_to_sql(
        self,
        connection: mysql.connector.connection_cext.CMySQLConnection,
        cursor: mysql.connector.cursor_cext.CMySQLCursor,
        *,
        lock_result_for_update: bool,
    ) -> tuple[_R, UpsertOneStatus] | None:
        return self._insert_to_sql(
            connection,
            cursor,
            or_update=False,
            lock_result_for_update=lock_result_for_update,
        )

    def upsert_to_sql(
        self,
        connection: mysql.connector.connection_cext.CMySQLConnection,
        cursor: mysql.connector.cursor_cext.CMySQLCursor,
        *,
        # XXX: Is the default value reasonable?
        lock_result_for_update: bool = False,
    ) -> tuple[_R, UpsertOneStatus] | None:
        return self._insert_to_sql(
            connection,
            cursor,
            or_update=True,
            lock_result_for_update=lock_result_for_update,
        )


@dataclasses.dataclass(frozen=True)
class UserModel(Model[int]):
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

    @typing_extensions.override
    def _primary_key_value(self) -> int:
        return self.uid


# A frozen class cannot inherit from a class that is not frozen
@typing.final
@dataclasses.dataclass(frozen=True)
class UserRecord(UserModel, Record[int, "UserRecord"]):
    @classmethod
    @typing_extensions.override
    def from_sql(
        cls,
        connection: mysql.connector.connection_cext.CMySQLConnection,
        cursor: mysql.connector.cursor_cext.CMySQLCursor,
        uid: int,
        /,
        *,
        lock_for_update: bool = True,
    ) -> UserRecord | None:
        return cls._from_sql(connection, cursor, uid, lock_for_update=lock_for_update)

    @classmethod
    @typing_extensions.override
    def from_sql_or_insert(
        cls,
        connection: mysql.connector.connection_cext.CMySQLConnection,
        cursor: mysql.connector.cursor_cext.CMySQLCursor,
        uid: int,
        /,
        *,
        lock_for_update: bool = True,
    ) -> UserRecord:
        return cls._from_sql_or_insert(
            connection, cursor, uid, lock_for_update=lock_for_update
        )

    @classmethod
    @typing_extensions.override
    def _patch_type(cls) -> type[UserRecordPatch]:
        return UserRecordPatch


@typing.final
@dataclasses.dataclass
class UserRecordPatch(RecordPatch[UserRecord, int]):
    # pylint: disable=invalid-name, too-many-instance-attributes
    # TODO: `UserRecord` and `UserRecordPatch` should have the same field names but different types;
    #   consider consolidating them.
    uid: ActivePrimaryValueExt[int]
    DCname: ActiveValueExt[str | None] = dataclasses.field(default_factory=Omitted)
    DCMail: ActiveValueExt[str | None] = dataclasses.field(default_factory=Omitted)
    githubName: ActiveValueExt[str | None] = dataclasses.field(default_factory=Omitted)
    githubMail: ActiveValueExt[str | None] = dataclasses.field(default_factory=Omitted)
    loveuwu: ActiveValueExt[bool] = dataclasses.field(default_factory=Omitted)
    point: ActiveValueExt[int] = dataclasses.field(default_factory=Omitted)
    ticket: ActiveValueExt[int] = dataclasses.field(default_factory=Omitted)
    charge_combo: ActiveValueExt[int] = dataclasses.field(default_factory=Omitted)
    next_lottery: ActiveValueExt[int] = dataclasses.field(default_factory=Omitted)
    last_charge: ActiveValueExt[datetime.datetime] = dataclasses.field(
        default_factory=Omitted
    )
    last_comment: ActiveValueExt[datetime.date] = dataclasses.field(
        default_factory=Omitted
    )
    today_comments: ActiveValueExt[int] = dataclasses.field(default_factory=Omitted)
    admkey: ActiveValueExt[str | None] = dataclasses.field(default_factory=Omitted)

    @classmethod
    @typing_extensions.override
    def new_omitted(cls, uid: int, /) -> typing.Self:
        return cls(Set(uid))

    @classmethod
    @typing_extensions.override
    def _record_type(cls) -> type[UserRecord]:
        return UserRecord
