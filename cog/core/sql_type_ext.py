from __future__ import annotations

import collections.abc
import datetime
import decimal
import enum
import time
import typing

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
        # Reason: Exact str required to prevent subclasses from altering invariants
        # pylint: disable-next=unidiomatic-typecheck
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

    def to_mysql_value(self) -> str:
        return ",".join(self.inner)

    @typing_extensions.override
    def __repr__(self) -> str:
        return f"{type(self).__name__}({self._inner!r})"

    @typing_extensions.override
    def __str__(self) -> str:
        return self.to_mysql_value()


# XXX: Some type may not be type of primary key. Not sure if there is some edge cases.
#   `mysql-connector-python/lib/mysql/connector/conversion.py` may be helpful
#   Some info may be lost by converting to Python type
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
"""non-None MySQLConvertibleType"""

MySQLConvertiblePrimaryTypeExt = MySQLConvertiblePrimaryType | CommaFreeStrSet
MySQLConvertibleTypeExt = mysql.connector.types.MySQLConvertibleType | CommaFreeStrSet

_MP = typing.TypeVar("_MP", bound=MySQLConvertiblePrimaryType)
_M = typing.TypeVar("_M", bound=mysql.connector.types.MySQLConvertibleType)


@typing.overload
def ext_to_orig(
    ext: CommaFreeStrSet,
) -> str: ...


@typing.overload
def ext_to_orig(
    ext: _MP,
) -> _MP: ...


@typing.overload
def ext_to_orig(
    ext: _M,
) -> _M: ...


def ext_to_orig(
    ext: MySQLConvertiblePrimaryTypeExt | MySQLConvertibleTypeExt,
) -> MySQLConvertiblePrimaryType | mysql.connector.types.MySQLConvertibleType:
    return ext.to_mysql_value() if isinstance(ext, CommaFreeStrSet) else ext
