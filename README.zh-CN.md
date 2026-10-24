# m3u-rehome 中文说明

音乐目录迁移后，用保守的路径后缀匹配修复本地 M3U/M3U8 列表。先生成可检查的计划，遇到同名歧义不猜测；导出前复核原列表和所选文件哈希，只创建新的列表，保留注释、顺序、重复项及换行。

需要 Python 3.11+，没有第三方运行时依赖。按英文 README 克隆、安装，运行 `python examples/demo.py` 可生成真正可读取的微型静音 WAV，并验证旧 Windows 路径到新目录的完整修复流程。

```sh
m3u-rehome plan old.m3u8 --library NewMusic -o repair.rehome.json
m3u-rehome apply repair.rehome.json -o mix.repaired.m3u8
```

请先检查计划里的匹配结果。默认要求至少两个尾部路径组成部分相同；只有文件名的列表需显式使用 `--min-suffix 1`。有歧义时，根据计划中的物理行号和候选路径，重新生成计划，例如 `--map '3=Artist/Album/song.wav'`。大小写折叠与 Unicode NFC 对比须显式启用。

唯一后缀不能证明录音版本正确，哈希只保证计划生成后所选字节没有变化。计划包含绝对路径和原始 URL，应作为私有本地数据保管。当前只支持 UTF8 本地列表，拒绝 HLS、链接/重解析点和未解决条目；不修改媒体、不联网、不编辑音乐播放器数据库。退出码 0 为成功，1 为需审阅或无法导出，2 为输入/过期计划/资源限制错误。完整限制见 [英文 README](README.md)。

卸载：`python -m pip uninstall m3u-rehome`，并自行删除生成的计划与新播放列表。
