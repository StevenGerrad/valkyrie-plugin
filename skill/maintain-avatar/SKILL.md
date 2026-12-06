---
name: maintain-avatar
description: 在 Valkyrie 工作区创建数字人、核对来源账号或更新显示名，并向后续采集任务提供稳定 ID 和目录名。
---

# 维护数字人

1. 定位用户本次使用的工作区，在 `data/avatar.json` 读取 `next_id` 和 `records`。新工作区的起点为 `{"next_id":1,"records":{}}`。
2. 以来源账号标识查找已有记录。例如从 Bilibili 空间链接提取 UID 核对是否已登记。同一账号沿用原 ID 和 slug，显示名可按用户提供的信息更新。
3. 新建时分配 `next_id` 并递增。以小写英文或拼音生成唯一的 `slug`，用下划线分词。登记项示例为 `{"name":"史诗级韭菜","slug":"shi_shi_ji_jiu_cai","source_urls":["https://space.bilibili.com/322005137"]}`。
4. 在目标工作区建立 `data/<slug>/`；转写或校对确有提示时，写入 `prompt/<slug>/`。ID 和 slug 在显示名变更后保持稳定。
5. 序列化对该登记表的写入。取得工作区写入锁后重读索引；在同目录临时文件写好 UTF-8 JSON 后用原子替换提交。返回全局数字人 ID、显示名和 slug。宿主调用资料 MCP 时使用整数 ID。
