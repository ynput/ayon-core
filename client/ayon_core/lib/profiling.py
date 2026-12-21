# -*- coding: utf-8 -*-
"""Provide profiling decorator."""
from __future__ import annotations

import os
import cProfile
import functools
from typing import Any, Callable, TypeVar, overload

_F = TypeVar("_F", bound=Callable[..., Any])


@overload
def do_profile(fn: _F, *, to_file: str | None = None) -> _F:
    ...


@overload
def do_profile(
    fn: None = None, *, to_file: str | None = None
) -> Callable[[_F], _F]:
    ...


def do_profile(
    fn: _F | None = None, *, to_file: str | None = None
) -> _F | Callable[[_F], _F]:
    """Wraps function in profiler run and print stat after it is done.

    Can be used as `@do_profile`, `@do_profile()` or
    `@do_profile(to_file="profile_{pid}.prof")`.

    Args:
        fn (Callable | None): Function to profile. Passed implicitly
            when used as `@do_profile` without parentheses.
        to_file (str | None): If specified, dumps stats into the file
            instead of printing. Can contain `{pid}` placeholder.

    """
    if fn is not None and not callable(fn):
        raise TypeError(
            f"do_profile expects a callable, got {fn!r}."
            " Pass the output path as 'to_file' keyword."
        )

    if to_file:
        to_file = to_file.format(pid=os.getpid())

    def _do_profile(func: _F) -> _F:
        @functools.wraps(func)
        def profiled(*args: Any, **kwargs: Any) -> Any:
            profiler = cProfile.Profile()
            profiler.enable()
            try:
                return func(*args, **kwargs)
            finally:
                profiler.disable()
                if to_file:
                    profiler.dump_stats(to_file)
                else:
                    profiler.print_stats()
        return profiled  # type: ignore[return-value]

    if fn is not None:
        return _do_profile(fn)
    return _do_profile
