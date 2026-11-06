from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from openpyxl import Workbook


@pytest.fixture(autouse=True)
def no_paid_qcc_credentials_in_tests(monkeypatch, tmp_path):
    # Explicit fake constructor credentials still work with MockTransport.
    monkeypatch.setenv('CARD_AUDIT_QCC_API_KEY', '')
    monkeypatch.setenv('CARD_AUDIT_QCC_SECRET_KEY', '')
    monkeypatch.setenv('CARD_AUDIT_ENTERPRISE_CACHE_DB_PATH', str(tmp_path / 'isolated_enterprise.db'))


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


@pytest.fixture
def workbook_path(tmp_path: Path) -> Path:
    path = tmp_path / "applications.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "制卡申请"
    sheet.append(HEADERS)
    sheet.append(
        [
            "A001",
            "913101010000000001",
            "华东测试科技有限公司",
            "新办业务",
            "操作员卡",
            "企业录入",
            "已处理",
            datetime(2026, 6, 16, 10, 0),
            "测试分中心",
            "",
            "OP001",
            "张经办",
            "110101199001010011",
            "13800000001",
            "上海市浦东新区测试路1号",
            "李法人",
            "110101198001010017",
            "13800000002",
            "王操作",
            "110101199201010013",
            "13800000003",
            "上海市浦东新区测试路1号 张经办",
            "通过",
            "通过",
            "通过",
            "通过",
            datetime(2026, 6, 10),
        ]
    )
    sheet.append(
        [
            "A002",
            "913101010000000002",
            "华东示例供应链有限公司",
            "新办业务",
            "操作员卡",
            "企业录入",
            "已处理",
            datetime(2026, 6, 16, 10, 20),
            "测试分中心",
            "",
            "OP002",
            "赵经办",
            "110101199303030014",
            "13800000004",
            "上海市浦东新区测试路1号",
            "李法人",
            "110101198001010017",
            "13800000002",
            "王操作",
            "110101199201010013",
            "13800000003",
            "上海市浦东新区测试路1号 赵经办",
            "通过",
            "未通过",
            "通过",
            "通过",
            datetime(2026, 5, 1),
        ]
    )
    sheet.append(
        [
            "A003",
            "913101010000000003",
            "江南演示贸易有限公司",
            "变更业务",
            "法人卡",
            "企业录入",
            "已处理",
            datetime(2026, 6, 18, 14, 0),
            "测试分中心",
            "",
            "",
            "钱经办",
            "110101199404040015",
            "13800000003",
            "江苏省苏州市工业园区演示路8号",
            "周法人",
            "110101197505050016",
            "13800000005",
            "孙操作",
            "110101199606060018",
            "13800000006",
            "江苏省苏州市工业园区演示路8号",
            "",
            "",
            "",
            "",
            datetime(2026, 6, 17),
        ]
    )
    workbook.save(path)
    workbook.close()
    return path
