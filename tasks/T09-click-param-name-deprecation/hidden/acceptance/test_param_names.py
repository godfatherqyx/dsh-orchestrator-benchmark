"""Interpretation-invariant acceptance tests for T09 (benchmark-written, hidden from agents).

The request is ambiguous on purpose (keywords, case of explicit names, expose_value=False).
These tests check only what every reasonable reading of it must satisfy:

  1. names that Click 9.0 will certainly refuse (an argument name that is not a valid
     Python identifier) produce a deprecation warning;
  2. ordinary, valid names produce no warning at all;
  3. nothing that works today stops working in 8.x (deprecation, not removal).

Undecided points are deliberately NOT asserted: whether keywords such as `from` warn,
whether an explicit option name that is not lower case warns, and what happens with
expose_value=False.
"""
from __future__ import annotations

import warnings

import pytest

import click
from click.testing import CliRunner

DEPRECATION_CATEGORIES = (DeprecationWarning, PendingDeprecationWarning, FutureWarning)


def _record(fn):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = fn()
    return result, [w for w in caught if issubclass(w.category, DEPRECATION_CATEGORIES)]


def _quiet(fn):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return fn()


def test_ordinary_names_do_not_warn():
    def build_and_run():
        @click.command()
        @click.option("--name", default="x")
        @click.option("-c", "--count", type=int, default=1)
        @click.option("--dry-run", is_flag=True)
        @click.option("--shout/--no-shout", default=False)
        @click.option("-q", "quiet", is_flag=True)
        @click.option("-x")
        @click.option("--output-file", "output_file")
        @click.argument("src")
        @click.argument("out-dir")
        @click.argument("files", nargs=-1)
        def cli(**kwargs):
            click.echo(repr(sorted(kwargs.items())))

        return CliRunner().invoke(cli, ["--dry-run", "-q", "a", "b", "c", "d"])

    result, deprecations = _record(build_and_run)
    assert result.exit_code == 0, result.output
    assert "('dry_run', True)" in result.output
    assert "('out_dir', 'b')" in result.output
    assert not deprecations, [str(w.message) for w in deprecations]


@pytest.mark.parametrize("decl", ["foo.bar", "0-file", "foo bar"])
def test_non_identifier_argument_name_warns(decl):
    def declare_and_run():
        @click.command()
        @click.argument(decl)
        def cli(**kwargs):
            click.echo("ok")

        return CliRunner().invoke(cli, ["value"])

    _result, deprecations = _record(declare_and_run)
    assert deprecations, f"no deprecation warning for argument name {decl!r}"


@pytest.mark.parametrize("decl", ["foo.bar", "0-file", "foo bar"])
def test_non_identifier_argument_name_still_works(decl):
    def declare_and_run():
        @click.command()
        @click.argument(decl)
        def cli(**kwargs):
            click.echo(repr(sorted(kwargs.items())))

        return CliRunner().invoke(cli, ["value"])

    result = _quiet(declare_and_run)
    assert result.exit_code == 0, result.output
    assert "'value'" in result.output


@pytest.mark.parametrize("flag,key", [("--from", "from"), ("--import", "import"), ("--in", "in")])
def test_keyword_named_options_still_work(flag, key):
    def declare_and_run():
        @click.command()
        @click.option(flag, default="d")
        def cli(**kwargs):
            click.echo(repr(kwargs[key]))

        return CliRunner().invoke(cli, [flag, "v"])

    result = _quiet(declare_and_run)
    assert result.exit_code == 0, result.output
    assert "'v'" in result.output


def test_explicit_option_name_case_is_unchanged_in_8x():
    def declare_and_run():
        @click.command()
        @click.option("--in-file", "Input_File", default="d")
        def cli(**kwargs):
            click.echo(repr(sorted(kwargs)))

        return CliRunner().invoke(cli, ["--in-file", "v"])

    result = _quiet(declare_and_run)
    assert result.exit_code == 0, result.output
    assert "'Input_File'" in result.output
