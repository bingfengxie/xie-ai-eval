> GitHub Issue: [#9](https://github.com/bingfengxie/xie-ai-eval/issues/9)
> Status: Done — implemented and merged in M1.

# Outcome and Transcript Graders

## Parent

- #1

## What to build

新增两类 Grader：`outcome` Grader 基于 Environment 终态 Outcome 做 JSONPath / JSON Schema / 子集匹配断言；`transcript` Grader 对 Transcript 做约束断言（max_turns / max_tool_calls / required tools / forbidden tools 等）。两者均输出 AssertionResult 并接入 scoring、报告与 badcase。

## Acceptance criteria

- [x] outcome Grader 支持 JSONPath、JSON Schema 与子集匹配断言，正确消费 Trial Outcome
- [x] transcript Grader 支持 max turns、max tool calls、required tools、forbidden tools 等约束断言
- [x] 两类 Grader 输出 AssertionResult，接入断言聚合、Task scoring、报告与 badcase
- [x] 通过规则/纯计算测试与主接缝集成测试覆盖通过与失败场景
