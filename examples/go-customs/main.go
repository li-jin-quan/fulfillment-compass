// 报关 agent 的 Go 版骨架，功能和 src/agents/customs_agent.py 是一回事。
//
// 约定很简单：从标准输入读一个 JSON（货物画像），往标准输出吐一个 JSON（报关结果）。
// 主程序怎么调你写的模块，联调的时候我来接，你只管把这两个 JSON 的字段对上。
//
// 试跑方式（装了 Go 的话）：
//   echo '{"category":"电子","raw":"1000件蓝牙耳机 货值5万美元","decl_value_usd":50000,"dest_country":"美国"}' | go run main.go
//
// 要改的地方都标了 TODO。
package main

import (
	"encoding/json"
	"fmt"
	"os"
)

// 进来的货，跟 Python 版的 profile 一个意思
type Cargo struct {
	Category     string  `json:"category"`
	Raw          string  `json:"raw"`
	DeclValueUSD float64 `json:"decl_value_usd"`
	DestCountry  string  `json:"dest_country"`
	WeightKG     float64 `json:"weight_kg"`
}

// 出去的结果，字段名跟 customs_agent.py 一字不差，别改名字，改了主程序对不上
type CustomsResult struct {
	HSCode         string   `json:"hs_code"`
	Desc           string   `json:"desc"`
	DeclElements   []string `json:"decl_elements"`
	InspectionRisk string   `json:"inspection_risk"`
	RiskNote       string   `json:"risk_note"`
	Certs          []string `json:"certs"`
	Basis          string   `json:"basis"`
	Confidence     string   `json:"confidence"`
}

// TODO: 换成读 data/hs_samples.json，现在先硬编码两条意思一下
var samples = map[string]CustomsResult{
	"电子": {
		HSCode:         "8518.30.0000",
		Desc:           "耳机、耳麦",
		DeclElements:   []string{"品名", "品牌类型", "出否享惠", "用途", "型号", "是否无线"},
		InspectionRisk: "中",
		RiskNote:       "带蓝牙的货在美国要 FCC，查验概率不低",
		Certs:          []string{"FCC ID（美国必）", "CE（欧盟）"},
		Basis:          "HS 第85章 8518.30：耳机耳塞，不管有没有转换器",
		Confidence:     "中-高 (样例匹配)",
	},
}

func main() {
	var cargo Cargo
	if err := json.NewDecoder(os.Stdin).Decode(&cargo); err != nil {
		fmt.Fprintln(os.Stderr, "读输入出错:", err)
		os.Exit(1)
	}

	// TODO: 现在只按品类一查了事，改成：
	//  1. 品类匹配不上再拿 raw 里的关键词兜一遍
	//  2. 按目的地加资质：美国 FCC / 欧盟 CE，两套不一样
	//  3. 样例库挪到 json 文件里，别硬编码
	if hit, ok := samples[cargo.Category]; ok {
		json.NewEncoder(os.Stdout).Encode(hit)
		return
	}

	// 认不出就直说，别编编码。这条是底线，跟 Python 版一个规矩。
	json.NewEncoder(os.Stdout).Encode(CustomsResult{
		HSCode:         "待人工归类",
		Desc:           "样例库没命中，找专业报关行确认",
		DeclElements:   []string{"品名", "材质", "用途", "品牌", "规格"},
		InspectionRisk: "未知",
		RiskNote:       "没命中样例库，不给归类建议",
		Certs:          []string{},
		Basis:          "样例库无匹配（不编编码）",
		Confidence:     "低",
	})
}
