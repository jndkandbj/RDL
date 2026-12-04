# Standalone OpenROAD RDLRouter

运行时只需要 Windows x64 的 `bin/rdl_router.exe`，网页由 Python 启动。无需安装完整 OpenROAD 或 OpenDB。可执行文件通过 stdin 接收一个 JSON 请求，stdout 输出逐行 JSON 诊断事件与最终结果，stderr 输出错误。

## 源码来源和许可

上游：The-OpenROAD-Project/OpenROAD，固定提交 `5df43f4989fe7c323a66b26c78e5f488f0c1e549`。

`upstream/RDLRouter.cpp/.h`、`RDLNet.cpp/.h`、`RDLSegment.cpp/.h` 为原始文件，不直接编辑。BSD-3-Clause 许可和原作者版权保留在 `upstream/LICENSE` 及文件头中。

第三方依赖：Boost 1.92 headers，许可在 `ucrt64/share/licenses/boost/LICENSE`；nlohmann/json 3.12 单头文件 `json.hpp`，许可在 `JSON-LICENSE.MIT`。发布源码或可执行文件时应一并保留这些许可。

## 可重复构建

开发环境使用 MSYS2 UCRT64 的 GCC（C++20）和随本目录保存的 Boost headers。默认编译器为 PATH 中的 g++，否则使用 `C:\msys64\ucrt64\bin\g++.exe`。

```powershell
python native/build.py
.\native\bin\rdl_router.exe --version
```

脚本先运行 `extract.py`，再静态编译 `main.cpp`。`generated/` 是机械生成的文件，修改应在抽取脚本或适配层进行。静态链接后无需 GCC DLL；可执行文件仍使用 Windows 系统库。

## 保留与适配范围

- 保留上游真实的图构建、Boost `astar_search_tree`、转弯启发项、目标选择、优先队列、拆线重布、RDLNet/RDLSegment 连接管理。
- `compat.h` 提供最小数据结构和几何接口，名字兼容 OpenDB，实际没有链接 OpenDB。去掉 GUI、via、数据库读写接口；Excel 由现有 Python 导入后传 JSON。
- 所有 Bump/Pad 使用上游 COVER-to-COVER 路由语义，动态选择目标；关闭矩形重叠预处理，以圆形接入和精确距离检查替代。
- `adapters.cpp` 实现圆形端点接入。基础网格保留全部边，搜索用 Boost filtered_graph 按当前网络检查圆与线段净距，替代上游边删除/恢复占用。这样同网嵌套圆不会错误封堵出线，也不会因恢复边遗漏其它占用。
- 支持负坐标；调整失败统计及早停条件，避免把端点覆盖率误作网络连通率。原上游日志中的 completion 仍表示端点覆盖率，最终网页统计由 Python 独立检查全部端点连通性。
- 增加搜索计数、2 百万扩展/次限制、300 秒总时限、最佳结果快照。`rdl/native_router.py` 处理取消、崩溃和超时，检查输出净距及全部端点连通性。引擎缺失或失败会报错，不回退为旧 Python A*。

内部精度 0.001 输入单位，宽度和间距向上取整，并对几何距离加小量保守余量；最终复核使用原输入坐标。混合线宽按最大宽度预留空间。40 轮重布不是完备性保证；改变线宽、间距、网格等参数可能改变结果。

## 验证

`python -m unittest discover -s tests -v` 覆盖原有导入与服务器功能、新引擎的嵌套圆/重合端点、独立连通性与净距检查、取消、缺失引擎及磁盘日志。

`python native/verify_actual.py` 使用项目父目录的两份实际 Excel 和 1/1/10 参数布线，保存完整结果与日志。这是基础线宽验证；表中待确认的加粗工艺要求未自动求解。
