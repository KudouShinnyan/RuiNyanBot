# tools：数据同步、自检与看门狗

## sync_data.py —— 角色数据同步

原神/星铁角色材料、攻略、别名表是本地数据集（`data/plugin/`），
秒回直接填，不临时抓网页；数据靠定期同步更新：

```bash
python3 tools/sync_data.py           # 从哔哩哔哩游戏 Wiki 同步全部
python3 tools/sync_data.py genshin   # 只同步原神（starrail 同理）
python3 tools/sync_data.py --check   # 只看本地规模/更新时间，不联网
```

- 同步保留 `aliases.json` 里运行时学到的别名（learned 段）。
- 角色数异常跌幅会拒绝覆盖，防止源站抽风冲掉本地数据。
- 本地查不到的角色，查询时会自动查 Wiki 补齐并存回本地，下次秒回。
- 建议每周同步一次，cron 示例（每周一凌晨 4 点）：

```cron
0 4 * * 1 cd /path/to/RuiNyanBot && python3 tools/sync_data.py >> sync.log 2>&1
```

寒霜/无尽的活动与熔炉数据（`data/wos_events.json`、`data/wos_furnace.json`）
是手工核实后落盘的静态数据，来源写在文件内，更新时改文件即可；
熊坑锚点等联盟自有参数在 `wos_events.json` 的 `bear_anchor_utc` 里填。

## scan_secrets.py —— 脱敏扫描

提交或打包前扫一遍，找疑似密钥、邮箱、手机号、长 ID、本机路径：

```bash
python3 tools/scan_secrets.py
```

有命中逐行列出，人工核查是误报还是真泄漏；退出码非 0 表示有命中。

## watchdog/ —— 桥接看门狗

每分钟巡检各桥接连接状态、掉线自动重启、QQ 沙箱回落恢复、
systemd unit 自愈，主+备双层防停摆。见
[`watchdog/README.md`](watchdog/README.md)。
