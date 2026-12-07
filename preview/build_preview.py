"""由现有 index.html 生成对比预览页（不修改原文件）。
用法: python3 build_preview.py
输出: preview/before.html（现状）、preview/after.html（新版）——均为内联后的单文件，双击即可打开。
"""
import re
from pathlib import Path

root = Path(__file__).resolve().parent.parent
here = Path(__file__).parent
static = root / "src" / "card_audit" / "static"
html = (static / "index.html").read_text(encoding="utf-8")


def inline(page: str, extra_css: str = "") -> str:
    def css(m):
        return "<style>\n" + (static / m.group(1)).read_text(encoding="utf-8") + "\n</style>"

    page = re.sub(r'<link rel="stylesheet" href="/assets/([\w.-]+)\?[^"]*" />', css, page)
    if extra_css:
        page = page.replace("</head>", "<style>\n" + extra_css + "\n</style>\n</head>", 1)

    mock = (here / "mock-data.js").read_text(encoding="utf-8")
    page = page.replace(
        '<script src="/assets/management.js',
        "<script>" + mock + "</script>\n<script src=\"/assets/management.js",
        1,
    )

    def js(m):
        # defer 对内联脚本无效，改为 DOMContentLoaded 后按顺序执行
        return "<script>" + (static / m.group(1)).read_text(encoding="utf-8") + "\n</script>"

    page = re.sub(r'<script src="/assets/([\w.-]+)\?[^"]*" defer></script>', js, page)
    return page


(here / "before.html").write_text(inline(html), encoding="utf-8")
after = inline(html, (here / "single-review-v3.css").read_text(encoding="utf-8"))
# 同时落地两处文案精简（采用新版时需同步改 index.html）
after = after.replace('placeholder="请输入完整申请单号"', 'placeholder="输入申请单号"')
after = after.replace("<h2>输入申请单号开始审核</h2>", "<h2>输入申请单号开始审核</h2>")
(here / "after.html").write_text(after, encoding="utf-8")
# 未选中任何记录时的空状态版本
(here / "after-empty.html").write_text(after.replace("<script>/* 预览用", "<script>window.__EMPTY=1;</script><script>/* 预览用", 1), encoding="utf-8")
print("ok")
