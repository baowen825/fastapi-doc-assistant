"""供不同检索方式共用的一条资料。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Evidence(BaseModel):
    """同一份资料被不同检索器找到时，使用同一个 id。"""

    model_config = ConfigDict(str_strip_whitespace=True, str_min_length=1, extra="forbid")

    # 必填：这条资料是谁、来自哪里、讲了什么。
    id: str
    source_type: Literal["error_rule", "official_doc", "history"]
    title: str
    content: str

    # 可选：本地案例可能没有网址，评分和 Token 数也可能还没算。
    source_url: str | None = None
    score: float | None = Field(default=None, allow_inf_nan=False)
    metadata: dict[str, object] = Field(default_factory=dict)
    tokens: int | None = Field(default=None, ge=0)


if __name__ == "__main__":
    # 直接运行本文件时演示两条资料，其他模块导入 Evidence 时不会执行。
    from error_hints import RULES

    rule = Evidence(
        id="rule:int_parsing",
        source_type="error_rule",
        title="Pydantic 整数解析规则",
        content=RULES["int_parsing"],
        source_url="https://docs.pydantic.dev/latest/errors/validation_errors/#int_parsing",
    )
    case = Evidence(
        id="case:demo",
        source_type="history",
        title="本地示例：limit 参数报错",
        content="将 limit=abc 改成 limit=10 后重试。",
    )

    for item in [rule, case]:
        print(item.title)
        print("正文", item.content)
        print("出处", item.source_url or item.id)
        print()
