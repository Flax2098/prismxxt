# prismxxt 1.0.0-rc001 Windows 发布说明

本版本面向 Windows x64，提供 Inno Setup 7 x64 安装包与便携版 ZIP。源码仓库为 https://github.com/Flax2098/prismxxt ，对应源码 tag 为 `v1.0.0-rc001`。

## 开源与再分发

prismxxt 自身以 [GNU GPL-3.0](../LICENSE) 开源。仓库保持公开，允许依照 GPL-3.0 fork、修改和再分发，并须保留许可证与来源说明。本发布不包含受限的 LightC 源码、资源或凭据。

## 文件校验

| 文件 | 大小 | SHA-256 |
| --- | ---: | --- |
| `prismxxt-1.0.0-rc001-x64-setup.exe` | 22,581,462 bytes | `098e305e527c7fafa6135d4c29af8a5516ee4bc6cd65e93912fdcb4550baab8e` |
| `prismxxt-1.0.0-rc001-portable-x64.zip` | 27,553,626 bytes | `c201a59195ab0938cc081ea4cd653c07c696920d5df4a9370b5e316d50266e77` |

包内 `studyflow.exe` SHA-256 为 `4aab4f1bc045bdfd57b595074b7828e07c05dc6817db3872e8aeb159bcee3a14`，sidecar `bin/studyflow-bridge/studyflow-bridge.exe` SHA-256 为 `e8d6cf685c3fbd6b7d4586a38984ef26e49a59c1b71c6f47d99427e38d76d13d`。

> `innoextract 1.9` 不兼容 Inno Setup 7.1.1 的 loader revision 2，因此安装包未进行工具级逐文件提取。编译器成功日志和便携 ZIP 的逐文件核验已记录在进度文档。
