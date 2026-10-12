from __future__ import annotations

from datetime import datetime
from pathlib import Path

from openpyxl import Workbook


OUTPUT = Path("data/demo_applications.xlsx")

HEADERS = [
    "申请单编号",
    "统一社会信用代码",
    "单位名称",
    "申请单类型",
    "申请卡类型",
    "数据来源",
    "申请单状态",
    "申请时间",
    "制卡机构",
    "法人卡号",
    "操作员卡号",
    "经办人",
    "经办人身份证",
    "经办人电话",
    "企业地址",
    "法定代表人姓名",
    "法人身份证号码",
    "法人电话",
    "操作员姓名",
    "操作员证件号码",
    "操作员电话",
    "邮寄信息",
    "政务平台核验结果",
    "人脸识别核验结果",
    "公章核验结果",
    "字迹核验结果",
    "企业成立日期",
]

ROWS = [
    [
        "DEMO001",
        "913101010000000001",
        "华东演示科技有限公司",
        "新办业务",
        "操作员卡",
        "企业录入",
        "待审核",
        datetime(2026, 6, 16, 10, 0),
        "演示分中心",
        "",
        "OP001",
        "张经办",
        "110101********0011",
        "138****0001",
        "上海市浦东新区演示路1号",
        "李法人",
        "110101********0017",
        "138****0002",
        "王操作",
        "110101********0013",
        "138****0003",
        "上海市浦东新区演示路1号 张经办",
        "通过",
        "通过",
        "通过",
        "通过",
        datetime(2026, 6, 10),
    ],
    [
        "DEMO002",
        "913101010000000002",
        "华东演示供应链有限公司",
        "新办业务",
        "操作员卡",
        "企业录入",
        "待审核",
        datetime(2026, 6, 16, 10, 20),
        "演示分中心",
        "",
        "OP002",
        "赵经办",
        "110101********0014",
        "138****0004",
        "上海市浦东新区演示路1号",
        "李法人",
        "110101********0017",
        "138****0002",
        "王操作",
        "110101********0013",
        "138****0003",
        "上海市浦东新区演示路1号 赵经办",
        "通过",
        "未通过",
        "通过",
        "通过",
        datetime(2026, 5, 1),
    ],
]


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "制卡申请"
    sheet.append(HEADERS)
    for row in ROWS:
        sheet.append(row)
    sheet.freeze_panes = "A2"
    workbook.save(OUTPUT)
    workbook.close()
    print(f"已生成脱敏演示数据：{OUTPUT.resolve()}")


if __name__ == "__main__":
    main()
