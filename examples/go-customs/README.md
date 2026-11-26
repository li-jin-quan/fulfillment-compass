# 用 Go 写模块的看这里

Python 不是硬要求。模块之间只认 JSON：**标准进、标准出**，你用什么语言都行。

Go 这边给了一个报关 agent 的骨架：`examples/go-customs/main.go`。

试跑：

```
echo '{"category":"电子","raw":"1000件蓝牙耳机"}' | go run main.go
```

能看到输出一段 JSON 就对了。字段名别改（hs_code、inspection_risk 这些），主程序靠名字对数据。

写完你的模块，联调的时候说一声，怎么挂进主链路我来接。
