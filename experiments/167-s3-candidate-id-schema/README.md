# 167 S3 在生成时限制候选 ID

| 字段 | 内容 |
| --- | --- |
| 编号 | `167-s3-candidate-id-schema` |
| 目的 | 检查 Qwen3-8B 的 `json_schema` 模式能否按候选表交付 10 个不同的整数 ID。 |
| 对象与范围 | 166 的冻结输入及模型配置。先试两道含越界 ID 的题，各发一次请求。 |
| 方法 | 保留原提示和其他请求参数，只替换 `response_format`。按当前题的候选 ID 枚举元素，要求恰好 10 项、互异且只有 `locations` 字段。 |
| 门槛 | 两题的原始回复都通过交付校验才发送剩余 10 题。全轮最多 12 次请求。 |
| 度量 | 交满题数、166 原命中保留数、照抄候选前 10 的题数及用量。空位按零计分。 |
| 验收 | 12 / 12 交满后冻结接口。 |
| 产物路径 | `runs/s3-function-locator/167-s3-candidate-id-schema/<时间戳>-pilot/` |

[硅基流动 API 文档](https://docs.siliconflow.cn/docs/api/chat-completions-post)
