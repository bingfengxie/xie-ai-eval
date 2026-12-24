> GitHub Issue: [#4](https://github.com/bingfengxie/xie-ai-eval/issues/4)
> Status: Done — implemented and merged in M1.

# Prefactor: contract legacy Python aliases and sync terminology docs

## Parent

- #1

## What to build

清理迁移期使用的旧 Python 类名别名与过时引用，只保留已确认的旧 YAML 字段兼容；同步更新 README、领域术语文档与相关示例，使代码、文档、测试术语一致。

## Acceptance criteria

- [x] 旧 Python 类名别名与过时导入已全部移除
- [x] 仅保留 spec 明确允许的旧 YAML 字段兼容
- [x] README/术语文档/示例中的旧术语已更新
- [x] 全量测试通过
