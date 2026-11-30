# Currently the database column naming is a mess,\
# let's keep that mess for now and probably fix them later.

# Minimal Python Version: 3.11
# Design primarily draws from SeaORM

from __future__ import annotations

import collections
import collections.abc
import dataclasses
import datetime
import decimal
import enum
import time
import typing

if typing.TYPE_CHECKING:
    import _typeshed  # https://github.com/python/typeshed/blob/main/stdlib/_typeshed/README.md
import mysql.connector.cursor_cext
import mysql.connector.types
import typing_extensions


class CommaFreeStrSet:
    """A subset of set[str]. At the very least, ensure that invariants remain controllable."""

    def __init__(self, values: collections.abc.Iterable[str] = ()) -> None:
        self._inner: set[str] = set()
        self.update(values)

    @property
    def inner(self) -> set[str]:
        for value in self._inner:
            try:
                self._validate(value)
            except Exception as e:
                e.add_note("Invariant is broken")
                raise
        return self._inner.copy()

    @staticmethod
    def _validate(value: str) -> None:
        if type(value) is not str:
            raise TypeError(f"Expected str, got {type(value).__name__}")
        if "," in value:
            raise ValueError(f"Comma is not allowed: {value!r}")
        # XXX: Required to test if it's okay to use in sql syntax as string
        # Including empty str only and such as `",b"` and `a,` (set(["", "b"]) and set(["a", ""]))
        # if "" in value:
        #     raise ValueError(f"Empty str is not allowed: {value!r}")

    def __contains__(self, value: object) -> bool:
        return value in self.inner

    def __iter__(self) -> collections.abc.Iterator[str]:
        return iter(self.inner)

    def __len__(self) -> int:
        return len(self.inner)

    def add(self, value: str) -> None:
        self._validate(value)
        self._inner.add(value)

    def discard(self, value: str) -> None:
        self._inner.discard(value)

    def update(self, *others: collections.abc.Iterable[str]) -> None:
        values = [value for other in others for value in other]
        for value in values:
            self._validate(value)
        self._inner.update(values)

    @typing_extensions.override
    def __repr__(self) -> str:
        return f"{type(self).__name__}({self._inner!r})"

    @typing_extensions.override
    def __str__(self) -> str:
        return ",".join(self.inner)


# XXX: Some type may not be type of primary key. Not sure if there is some edge cases.
#   `mysql-connector-python/lib/mysql/connector/conversion.py` may be helpful
#   Some info may be lost by converting to Python type
# non-None MySQLConvertibleType (not including composite primary key)
MySQLConvertiblePrimaryType = (
    decimal.Decimal
    | bytes
    | datetime.date
    | datetime.datetime
    | float
    | int
    | str
    | datetime.time
    | datetime.timedelta
    | enum.Enum
    | bool
    | time.struct_time
)


# TODO: primary key value type
def fetch_exactly_one_by_primary_key(
    cursor: mysql.connector.cursor_cext.CMySQLCursor,
    table: str,
    prim_name: str,
    prim_value: MySQLConvertiblePrimaryType,
    *,
    lock_for_update: bool,
) -> dict[str, mysql.connector.types.RowItemType] | None:
    query = f"SELECT * FROM `{table}` WHERE `{prim_name}` = %s"
    if lock_for_update:
        if cursor._connection._autocommit:  # pyright: ignore[reportPrivateUsage]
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
    col_kv: dict[str, Set[V]],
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
        (k, v.value if not isinstance(v.value, CommaFreeStrSet) else v.value.__str__())
        for (k, v) in col_kv.items()
    ]
    keys: tuple[str, ...]
    vals: tuple[mysql.connector.types.MySQLConvertibleType, ...]
    keys, vals = zip(*items, strict=True)
    keys_s = ",".join(f"`{k}`" for k in keys)
    upd_s = ",".join(f"{k}=%s" for k, _ in items)
    # XXX: What if identifier itself have backtick?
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
def iter_fields(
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


PVT = MySQLConvertiblePrimaryType | CommaFreeStrSet
VT = mysql.connector.types.MySQLConvertibleType | CommaFreeStrSet

PV = typing.TypeVar("PV", bound=PVT)
V = typing.TypeVar("V", bound=VT)


@dataclasses.dataclass(frozen=True)
class Set(typing.Generic[V]):
    value: V


@dataclasses.dataclass(frozen=True)
class Unchanged(typing.Generic[V]):
    value: V


@dataclasses.dataclass(frozen=True)
class Default:
    pass


# TODO: Default variant may be useful for auto-increment type
ActivePrimaryValue: typing.TypeAlias = Set[PV] | Unchanged[PV]
ActiveValue: typing.TypeAlias = Set[V] | Unchanged[V] | Default


@dataclasses.dataclass(frozen=True)
class UserModel:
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
class UserRecord(UserModel):
    @classmethod
    def from_sql(
        cls,
        cursor: mysql.connector.cursor_cext.CMySQLCursor,
        uid: int,
        *,
        lock_for_update: bool = True,
    ) -> UserRecord | None:
        data = fetch_exactly_one_by_primary_key(
            cursor,
            cls._table_name,
            cls._primary_key,
            uid,
            lock_for_update=lock_for_update,
        )

        if data is None:
            return None

        # FIXME: How to let static type checking pass
        # d: dict[str, Set[VT]]
        # UserRecordPatchDict
        d: dict[str, Set[typing.Any]] = {
            k: Set(v if not isinstance(v, set) else CommaFreeStrSet(v))
            for (k, v) in data.items()
        }

        record = UserRecordPatch(**d)

        for key, val in iter_fields(record):
            match val:
                case Set(_):
                    pass
                case Default():
                    raise RuntimeError(
                        f"SQL is not return all fields, such as the field `{key}`"
                    )
                case _:
                    typing_extensions.assert_never(val)

        return UserRecord(**{k: v.value for k, v in iter_fields(record)})

    def to_patch(self) -> UserRecordPatch:
        # XXX: ChatGPT think this usage of asdict (deepcopy) may be unneccessary cost, but I think it may break mutable container in UserRecord...maybe(?)
        d: dict[str, Unchanged[typing.Any]] = {
            k: Unchanged(v) for k, v in dataclasses.asdict(self)
        }
        return UserRecordPatch(**d)


@dataclasses.dataclass
class UserRecordPatch:
    _record_type: typing.ClassVar[type[UserRecord]] = UserRecord
    uid: ActivePrimaryValue[int]
    DCname: ActiveValue[str | None] = Default()
    DCMail: ActiveValue[str | None] = Default()
    githubName: ActiveValue[str | None] = Default()
    githubMail: ActiveValue[str | None] = Default()
    loveuwu: ActiveValue[bool] = Default()
    point: ActiveValue[int] = Default()
    ticket: ActiveValue[int] = Default()
    charge_combo: ActiveValue[int] = Default()
    next_lottery: ActiveValue[int] = Default()
    last_charge: ActiveValue[datetime.datetime] = Default()
    last_comment: ActiveValue[datetime.date] = Default()
    today_comments: ActiveValue[int] = Default()
    admkey: ActiveValue[str | None] = Default()

    def to_sql(self, cursor: mysql.connector.cursor_cext.CMySQLCursor) -> None:
        RT = self._record_type
        primary_key = RT._primary_key  # pyright: ignore[reportPrivateUsage]
        to_upsert: dict[str, Set[VT]] = {}
        for key, val in iter_fields(self):
            if key == primary_key:
                continue
            if isinstance(val, Set):
                to_upsert[key] = val
        if not to_upsert:
            return
        upsert(
            cursor,
            RT._table_name,  # pyright: ignore[reportPrivateUsage]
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
