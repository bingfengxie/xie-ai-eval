from __future__ import annotations

import pytest

from com.ai.eval.core.matching import (
    MISSING,
    apply_check,
    infer_match,
    resolve_path,
)


@pytest.mark.parametrize(
    "path,expected",
    [
        ("$", {"a": 1}),
        ("$.a", 1),
        ("$.a.b[0].c", "x"),
        ("$.a.b[1]", 2),
        ("$.missing", MISSING),
        ("$.a.b[5]", MISSING),
        ("$.a.b[-1]", MISSING),
        ("not-a-path", MISSING),
    ],
)
def test_resolve_path(path, expected):
    root = {"a": 1, "b": {"ignored": True}}
    if path == "$.a.b[0].c":
        root = {"a": {"b": [{"c": "x"}]}}
    elif path == "$.a.b[1]":
        root = {"a": {"b": [1, 2]}}
    else:
        root = {"a": 1}
    assert resolve_path(root, path) == expected


def test_bool_inference_is_strict():
    assert infer_match(True, True)
    assert not infer_match(True, 1)
    assert not infer_match(False, 0)
    assert infer_match(False, False)


def test_number_inference():
    assert infer_match(10, 10.0)
    assert infer_match(0, 0.0)
    assert not infer_match(10, "10")
    assert not infer_match(True, 1)


def test_string_comparison_and_regex():
    assert infer_match("<=100", 100)
    assert infer_match("<=100", 99.5)
    assert infer_match("<= 100", "100")
    assert infer_match("> 0", "3")
    assert infer_match("!= 5", 6)
    assert infer_match("== 3", 3.0)
    assert not infer_match("<=100", 101)
    assert not infer_match("<=100", "abc")
    assert infer_match("成功.*", "成功创建活动")
    assert not infer_match("成功.*创建", "成功创建活动")
    assert not infer_match("成功.*", "前缀成功创建活动")
    assert not infer_match("a.*", 1)


def test_array_unordered_one_to_one_recursive():
    assert infer_match(["a", {"k": 1}], ["b", {"k": 1, "x": 2}, "a"])
    assert not infer_match(["a", "a"], ["a"])
    assert not infer_match(["a"], "a")
    # JSON array string is decoded automatically
    assert infer_match([1, 2], '[2, 1, 3]')


def test_object_subset_recursive():
    assert infer_match(
        {"status": "resolved", "amount": "<=100"}, {"status": "resolved", "amount": 50, "extra": 1}
    )
    assert not infer_match({"status": "resolved"}, {"status": "open"})
    assert not infer_match({"status": "resolved"}, ["resolved"])


def test_nested_strings_follow_same_rules():
    assert infer_match({"msg": "成功.*", "count": ">=2"}, {"msg": "成功创建", "count": "3"})


def test_check_missing_path_and_value_fail():
    assert apply_check({"value": 1}, {})[0] is False
    assert apply_check({"op": "exists"}, {"a": 1})[0] is False
    assert apply_check({"path": "$.a"}, {"a": 1})[0] is False


def test_exists_default_true_and_false():
    assert apply_check({"path": "$.a", "op": "exists"}, {"a": 1})[0] is True
    assert apply_check({"path": "$.a", "op": "exists", "value": False}, {"a": 1})[0] is False
    assert apply_check({"path": "$.b", "op": "exists", "value": False}, {"a": 1})[0] is True
    assert apply_check({"path": "$.b", "op": "exists"}, {"a": 1})[0] is False


def test_missing_path_for_non_exists_ops_fails():
    for op in (None, "eq", "ne", "gt", "gte", "lt", "lte", "regex", "contains", "in"):
        check = {"path": "$.missing", "value": 1}
        if op:
            check["op"] = op
        passed, reason, _ = apply_check(check, {"a": 1})
        assert passed is False
        assert "path not found" in reason


def test_explicit_ops():
    root = {"s": "abc", "n": 10, "arr": [1, {"k": 2}], "obj": {"a": 1}, "strnum": "12"}
    assert apply_check({"path": "$.s", "op": "eq", "value": "abc"}, root)[0]
    assert not apply_check({"path": "$.s", "op": "eq", "value": "a.*"}, root)[0]
    assert apply_check({"path": "$.s", "op": "ne", "value": "x"}, root)[0]
    assert apply_check({"path": "$.n", "op": "gt", "value": 9}, root)[0]
    assert apply_check({"path": "$.n", "op": "gte", "value": 10}, root)[0]
    assert apply_check({"path": "$.n", "op": "lt", "value": 11}, root)[0]
    assert apply_check({"path": "$.n", "op": "lte", "value": 10}, root)[0]
    assert apply_check({"path": "$.strnum", "op": "gte", "value": 10}, root)[0]
    assert apply_check({"path": "$.s", "op": "regex", "value": "a.c"}, root)[0]
    assert apply_check({"path": "$.arr", "op": "contains", "value": {"k": 2}}, root)[0]
    assert apply_check({"path": "$.arr", "op": "contains", "value": [1, {"k": 2}]}, root)[0]
    assert apply_check({"path": "$.n", "op": "in", "value": [1, 10, 20]}, root)[0]
    assert not apply_check({"path": "$.arr", "op": "in", "value": [1]}, root)[0]


def test_unknown_op_fails():
    passed, reason, _ = apply_check({"path": "$.a", "op": "wat", "value": 1}, {"a": 1})
    assert passed is False
    assert "unsupported op" in reason


def test_equivalences():
    root = {"a": 100, "b": "alpha"}
    assert apply_check({"path": "$.a", "value": "<=100"}, root)[0] == apply_check(
        {"path": "$.a", "op": "lte", "value": 100}, root
    )[0]
    assert apply_check({"path": "$.b", "value": "a.*"}, root)[0] == apply_check(
        {"path": "$.b", "op": "regex", "value": "a.*"}, root
    )[0]
