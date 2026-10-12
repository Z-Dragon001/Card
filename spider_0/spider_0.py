# -*- coding: utf-8 -*-
import os
import sys
import time
import pandas as pd
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import (
    TimeoutException, NoSuchElementException,
    StaleElementReferenceException, ElementClickInterceptedException
)
from selenium.webdriver.firefox.options import Options as FirefoxOptions

# ========== 配置 ==========
HOME_URL = "https://i.chinaport.gov.cn/deskserver/sw/deskIndex?menu_id=nrasuc"
QUERY_URL = "https://i.chinaport.gov.cn/rasucwebserver/pages/rasuc/nuraList/html/apfListRaAll.html?ngBasePath=https%3A%2F%2Fi.chinaport.gov.cn%3A443%2Frasucwebserver%2F"

APF_TYPE = "newly"
STATUS = "ok"
ACCEPTANCE = "24"

TIMEOUT = 25
TARGET_COUNT = int(sys.argv[1]) if len(sys.argv) > 1 else 3
MAX_SEQ_ATTEMPTS = 3
MAX_PAGE_RETRY = 4
MAX_PAGES = 200
OUTPUT_FILE = "2026年业务表.xlsx"
PROGRESS_FILE = "2026年业务表_progress.xlsx"

firefox_options = FirefoxOptions()
driver = webdriver.Firefox(options=firefox_options)
wait = WebDriverWait(driver, TIMEOUT)


# ========== 通用工具 ==========
def safe_click(element):
    try:
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", element)
        time.sleep(0.2)
        element.click()
    except (ElementClickInterceptedException, StaleElementReferenceException):
        driver.execute_script("arguments[0].click();", element)


def wait_table_loaded(timeout=15):
    try:
        WebDriverWait(driver, timeout).until(
            EC.invisibility_of_element_located((By.CLASS_NAME, "fixed-table-loading"))
        )
    except TimeoutException:
        pass
    time.sleep(0.8)


# ========== 1. 手动登录 ==========
driver.get(HOME_URL)
print("请手动完成登录（如扫码、插卡等），然后按回车继续...")
input()
driver.get(HOME_URL)
time.sleep(2)


# ========== 2. 进入查询页面 ==========
def go_to_query_page():
    driver.get(QUERY_URL)
    try:
        wait.until(EC.presence_of_element_located((By.ID, "apfType")))
        print("✅ 已进入申请单查询页面")
        return True
    except TimeoutException:
        print("❌ 进入查询页面超时")
        return False


# ========== 3. 设置筛选条件 ==========
def apply_filters():
    for attempt in range(3):
        try:
            time.sleep(1)
            select = wait.until(EC.element_to_be_clickable((By.ID, "apfType")))
            select.click()
            time.sleep(0.3)
            driver.find_element(By.XPATH, f"//option[@value='{APF_TYPE}']").click()
            time.sleep(0.3)

            select = driver.find_element(By.ID, "status")
            select.click()
            time.sleep(0.3)
            driver.find_element(By.XPATH, f"//option[@value='{STATUS}']").click()
            time.sleep(0.3)

            select = driver.find_element(By.ID, "acceptance")
            select.click()
            time.sleep(0.3)
            driver.find_element(By.XPATH, f"//option[@value='{ACCEPTANCE}']").click()
            time.sleep(0.3)

            driver.find_element(By.ID, "searchBtn").click()
            wait_table_loaded()
            time.sleep(1)
            return True
        except Exception as e:
            print(f"设置筛选条件第{attempt+1}次尝试失败: {e}")
            time.sleep(2)
    return False


# ========== 4. 重置到列表页 ==========
def reset_to_list_page():
    driver.get(QUERY_URL)
    time.sleep(2)
    try:
        wait.until(EC.presence_of_element_located((By.ID, "apfType")))
    except Exception:
        print("⚠️ 加载查询页面失败")
        return False
    if not apply_filters():
        print("⚠️ 重新应用筛选失败")
        return False
    return True


# ========== 5. 翻页 ==========
def click_next_page():
    try:
        next_li = driver.find_element(By.XPATH, "//li[contains(@class,'page-next')]")
        cls = next_li.get_attribute('class') or ''
        if 'disabled' in cls:
            return False
        clicked = False
        try:
            next_a = next_li.find_element(By.TAG_NAME, "a")
            a_cls = next_a.get_attribute('class') or ''
            if 'disabled' not in a_cls:
                safe_click(next_a)
                clicked = True
        except NoSuchElementException:
            pass
        if not clicked:
            safe_click(next_li)
        time.sleep(1.3)
        wait_table_loaded()
        return True
    except NoSuchElementException:
        return False


def go_to_page(target_page):
    """整页重载 → 应用筛选 → 翻到 target_page"""
    print(f"  🔄 翻到第 {target_page} 页...")
    for retry in range(MAX_PAGE_RETRY):
        try:
            if not reset_to_list_page():
                print(f"  第{retry+1}次重置失败")
                time.sleep(2)
                continue
            if target_page == 1:
                print(f"  ✅ 已到达第 {target_page} 页")
                return True
            for i in range(target_page - 1):
                if not click_next_page():
                    raise Exception(f"翻到第 {i+2} 页失败")
            print(f"  ✅ 已到达第 {target_page} 页")
            return True
        except Exception as e:
            print(f"  翻到第 {target_page} 页失败（第{retry+1}次）：{e}")
            time.sleep(2)
    return False


# ========== 6. 列表数据 ==========
def get_all_seqs_in_current_page():
    seqs = []
    try:
        rows = driver.find_elements(By.XPATH, "//table[@id='table']/tbody/tr")
        for row in rows:
            tds = row.find_elements(By.TAG_NAME, "td")
            if len(tds) >= 2:
                s = tds[1].text.strip()
                if s:
                    seqs.append(s)
    except Exception:
        pass
    return seqs


def extract_row_data(row):
    """列表行有 15 列"""
    try:
        tds = row.find_elements(By.TAG_NAME, "td")
        if len(tds) < 15:
            return None
        return {
            '序号': tds[0].text.strip(),
            '申请单编号': tds[1].text.strip(),
            '统一社会信用代码': tds[2].text.strip(),
            '单位名称': tds[3].text.strip(),
            '申请单类型': tds[4].text.strip(),
            '申请卡类型': tds[5].text.strip(),
            '数据来源': tds[6].text.strip(),
            '申请单状态': tds[7].text.strip(),
            '申请时间': tds[8].text.strip(),
            '受理人姓名': tds[9].text.strip(),
            '受理时间': tds[10].text.strip(),
            '制卡机构': tds[11].text.strip(),
            '操作提醒': tds[12].text.strip(),   # 人脸核验状态
        }
    except StaleElementReferenceException:
        return None


# ========== 7. ★★★ 人脸核验结果抓取 ★★★ ==========
def find_face_verify_button(row):
    """行内的『人脸核验结果查看』按钮：id=faceScanDetails，class 含 faceScanDetails"""
    try:
        return row.find_element(By.XPATH, ".//button[contains(@class,'faceScanDetails')]")
    except NoSuchElementException:
        try:
            return row.find_element(By.XPATH, ".//button[@id='faceScanDetails']")
        except NoSuchElementException:
            return None


def get_active_face_layer():
    """返回当前可见的 layui iframe 弹窗"""
    try:
        layers = driver.find_elements(
            By.XPATH, "//div[contains(@class,'layui-layer-iframe')]"
        )
        for l in layers:
            try:
                if l.is_displayed():
                    return l
            except StaleElementReferenceException:
                continue
    except Exception:
        pass
    return None


def close_face_modal():
    """关闭 layui 弹窗"""
    layer = get_active_face_layer()
    if layer is None:
        return False
    try:
        close_btn = layer.find_element(
            By.XPATH, ".//a[contains(@class,'layui-layer-close')]"
        )
        safe_click(close_btn)
        time.sleep(0.8)
        try:
            WebDriverWait(driver, 5).until(EC.staleness_of(layer))
        except TimeoutException:
            pass
        return True
    except Exception:
        try:
            driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
            time.sleep(0.8)
        except Exception:
            pass
        return False


def fetch_face_verification():
    """
    假定弹窗已打开。切到 iframe → 点『人脸核验结果』tab → 解析 #face_table。
    返回 dict。
    """
    names, results, details = [], [], []
    try:
        # 等弹窗出现
        layer = None
        for _ in range(20):
            layer = get_active_face_layer()
            if layer:
                break
            time.sleep(0.3)
        if layer is None:
            print("    ⚠️ 未检测到人脸核验弹窗")
            return {'人脸核验_人员姓名': '', '人脸核验_结果': '', '人脸核验_明细': ''}

        iframe = layer.find_element(By.TAG_NAME, "iframe")
        driver.switch_to.frame(iframe)
        time.sleep(1.2)

        # ★★★ 关键：点击『人脸核验结果』tab ★★★
        try:
            tab_result = WebDriverWait(driver, 10).until(
                EC.element_to_be_clickable(
                    (By.XPATH, "//span[@data-target='face-verification-checklist']")
                )
            )
            safe_click(tab_result)
            time.sleep(0.8)
            print("    ✅ 已点击『人脸核验结果』tab")
        except Exception as e:
            print(f"    ⚠️ 点击『人脸核验结果』tab 失败：{e}")

        # 等 face_table 出现并渲染好
        try:
            WebDriverWait(driver, 10).until(
                EC.visibility_of_element_located((By.ID, "face_table"))
            )
        except TimeoutException:
            pass

        # 等 loading 消失
        try:
            WebDriverWait(driver, 8).until(
                EC.invisibility_of_element_located(
                    (By.XPATH, "//table[@id='face_table']/ancestor::div[contains(@class,'fixed-table-container')]//div[contains(@class,'fixed-table-loading')]")
                )
            )
        except TimeoutException:
            pass
        time.sleep(0.6)

        # 解析 face_table
        try:
            rows = driver.find_elements(By.XPATH, "//table[@id='face_table']/tbody/tr")
            print(f"    [调试] face_table 行数：{len(rows)}")
            for r in rows:
                tds = r.find_elements(By.TAG_NAME, "td")
                if len(tds) >= 7:
                    name = tds[1].text.strip()
                    ptype = tds[2].text.strip()
                    result = tds[5].text.strip()
                    if name:
                        names.append(name)
                        results.append(result)
                        details.append(f"{name}({ptype}):{result}")
        except Exception as e:
            print(f"    解析 face_table 失败: {e}")

    except Exception as e:
        print(f"    读取人脸核验 iframe 失败: {e}")
    finally:
        try:
            driver.switch_to.default_content()
        except Exception:
            pass

    close_face_modal()

    return {
        '人脸核验_人员姓名': '、'.join(names),
        '人脸核验_结果': '、'.join(results),
        '人脸核验_明细': ' | '.join(details),
    }


# ========== 8. 详情数据 ==========
def extract_detail_from_current_page():
    detail = {}
    time.sleep(1)

    try:
        tab1 = driver.find_element(By.XPATH, "//div[@data-page='1']")
        safe_click(tab1)
        time.sleep(0.5)
        detail['经办人'] = driver.find_element(By.ID, "contactName").get_attribute("value") or ""
        detail['经办人身份证'] = driver.find_element(By.ID, "contactIdNumber").get_attribute("value") or ""
        detail['经办人电话'] = driver.find_element(By.ID, "contactMobile").get_attribute("value") or ""
    except Exception as e:
        print(f"提取经办人失败: {e}")
        detail['经办人'] = detail['经办人身份证'] = detail['经办人电话'] = ""

    try:
        tab2 = driver.find_element(By.XPATH, "//div[@data-page='2']")
        safe_click(tab2)
        time.sleep(0.5)
        detail['企业地址'] = driver.find_element(By.ID, "entAddress").get_attribute("value") or ""
        detail['法定代表人姓名'] = driver.find_element(By.ID, "lawManName").get_attribute("value") or ""
        detail['法人身份证号码'] = driver.find_element(By.ID, "lawManIdNumber").get_attribute("value") or ""
        detail['法人电话'] = driver.find_element(By.ID, "lawManMobile").get_attribute("value") or ""
        try:
            detail['法人卡号'] = driver.find_element(By.ID, "legalCardNo").get_attribute("value") or ""
        except Exception:
            detail['法人卡号'] = ""
    except Exception as e:
        print(f"提取单位/法人失败: {e}")
        detail['企业地址'] = detail['法定代表人姓名'] = detail['法人身份证号码'] = detail['法人电话'] = detail['法人卡号'] = ""

    try:
        tab3 = driver.find_element(By.XPATH, "//div[@data-page='3']")
        safe_click(tab3)
        time.sleep(0.5)
        try:
            table = driver.find_element(By.ID, "legalTbale")
            rows = table.find_elements(By.XPATH, ".//tbody/tr")
            if rows:
                cells = rows[0].find_elements(By.TAG_NAME, "td")
                if len(cells) >= 4:
                    detail['操作员姓名'] = cells[1].text.strip()
                    detail['操作员证件号码'] = cells[3].text.strip()
                else:
                    detail['操作员姓名'] = detail['操作员证件号码'] = ""
            else:
                detail['操作员姓名'] = detail['操作员证件号码'] = ""
        except Exception:
            detail['操作员姓名'] = detail['操作员证件号码'] = ""
        try:
            detail['操作员电话'] = driver.find_element(By.ID, "legalPhone").get_attribute("value") or ""
        except Exception:
            detail['操作员电话'] = ""
        detail['操作员卡号'] = ""
    except Exception as e:
        print(f"提取操作员失败: {e}")
        detail['操作员姓名'] = detail['操作员证件号码'] = detail['操作员电话'] = detail['操作员卡号'] = ""

    try:
        tab4 = driver.find_element(By.XPATH, "//div[@data-page='4']")
        safe_click(tab4)
        time.sleep(0.5)
        detail['备注'] = driver.find_element(By.ID, "remarks").get_attribute("value") or ""
    except Exception:
        detail['备注'] = ""

    return detail


# ========== 9. 处理单个申请单 ==========
def process_single_application(seq):
    try:
        row = driver.find_element(By.XPATH, f"//td[text()='{seq}']/parent::tr")
    except NoSuchElementException:
        print(f"    找不到序号 {seq} 的行")
        return None, False

    base = extract_row_data(row)
    if not base:
        print(f"    序号 {seq} 列表行数据不完整")
        return None, False

    # ---- 9.1 先抓人脸核验（在点击查看之前） ----
    face_info = {'人脸核验_人员姓名': '', '人脸核验_结果': '', '人脸核验_明细': ''}
    face_btn = find_face_verify_button(row)
    if face_btn is None:
        print(f"    ⚠️ 序号 {seq} 未找到『人脸核验』按钮，跳过")
    else:
        try:
            safe_click(face_btn)
            time.sleep(1.5)
            face_info = fetch_face_verification()
            print(f"    👤 人脸核验：{face_info.get('人脸核验_明细') or '（空）'}")
        except Exception as e:
            print(f"    人脸核验处理失败：{e}")
            try:
                driver.switch_to.default_content()
            except Exception:
                pass
            close_face_modal()

    # ---- 9.2 重新定位行（避免 stale）再点『查看』进详情 ----
    try:
        row = driver.find_element(By.XPATH, f"//td[text()='{seq}']/parent::tr")
        view_btn = row.find_element(By.XPATH, ".//button[@id='lookDetail']")
    except (NoSuchElementException, StaleElementReferenceException):
        print(f"    序号 {seq} 未找到『查看』按钮")
        return None, False

    try:
        safe_click(view_btn)
    except Exception as e:
        print(f"    点击『查看』失败：{e}")
        return None, False

    time.sleep(2)
    try:
        WebDriverWait(driver, 15).until(
            EC.presence_of_element_located((By.XPATH, "//div[@data-page='1']"))
        )
    except TimeoutException:
        pass

    try:
        detail = extract_detail_from_current_page()
    except Exception as e:
        print(f"    提取详情失败：{e}")
        return None, False

    return {**base, **face_info, **detail}, True


# ========== 10. 保存 ==========
COLS = ['序号', '申请单编号', '统一社会信用代码', '单位名称', '申请单类型', '申请卡类型',
        '数据来源', '申请单状态', '申请时间', '受理人姓名', '受理时间', '制卡机构', '操作提醒',
        '人脸核验_人员姓名', '人脸核验_结果', '人脸核验_明细',
        '法人卡号', '操作员卡号',
        '经办人', '经办人身份证', '经办人电话', '企业地址', '法定代表人姓名',
        '法人身份证号码', '法人电话', '操作员姓名', '操作员证件号码', '操作员电话', '备注']


def save_data(data, output_file=OUTPUT_FILE, quiet=False):
    if not data:
        print("⚠️ 没有数据可保存")
        return
    df = pd.DataFrame(data)
    existing = [c for c in COLS if c in df.columns]
    df = df[existing]
    try:
        df.to_excel(output_file, index=False)
        if not quiet:
            print(f"\n✅ 数据已保存至 {output_file}，共 {len(data)} 条记录")
    except PermissionError:
        ts = time.strftime("%Y%m%d_%H%M%S")
        alt = os.path.splitext(output_file)[0] + f"_{ts}.xlsx"
        df.to_excel(alt, index=False)
        print(f"\n⚠️ 原文件被占用，已另存为 {alt}，共 {len(data)} 条记录")
    except Exception as e:
        print(f"\n⚠️ 保存失败：{e}")


# ========== 11. 主循环 ==========
all_data = []
page_num = 1
global_processed_seqs = set()

print(f"\n🎯 目标抓取 {TARGET_COUNT} 条数据\n")

if not go_to_page(1):
    print("❌ 无法加载第一页，退出")
    driver.quit()
    exit()

while page_num <= MAX_PAGES:
    if len(all_data) >= TARGET_COUNT:
        print(f"\n🎯 已达到目标数量 {TARGET_COUNT} 条，停止抓取")
        break

    print(f"\n{'='*50}")
    print(f"正在处理第 {page_num} 页... (已抓取 {len(all_data)}/{TARGET_COUNT})")
    print(f"{'='*50}")

    wait_table_loaded()
    time.sleep(1)

    all_seqs = get_all_seqs_in_current_page()
    if not all_seqs:
        print("当前页无数据，结束")
        break

    pending_seqs = [s for s in all_seqs if s not in global_processed_seqs]
    if not pending_seqs:
        print("当前页所有记录已处理完毕，准备翻页")
        page_num += 1
        if not go_to_page(page_num):
            print("无法翻到下一页，结束")
            break
        continue

    print(f"本页待处理: {len(pending_seqs)} 条")

    page_processed = 0
    page_failed = 0

    for idx, seq in enumerate(pending_seqs):
        if len(all_data) >= TARGET_COUNT:
            print(f"\n🎯 已达到目标数量 {TARGET_COUNT} 条，停止抓取")
            break

        print(f"\n正在处理: {seq} (已抓取 {len(all_data)}/{TARGET_COUNT})")

        got = False
        for attempt in range(MAX_SEQ_ATTEMPTS):
            result, success = process_single_application(seq)
            if success and result:
                all_data.append(result)
                global_processed_seqs.add(seq)
                page_processed += 1
                got = True
                print(f"  ✅ 成功: {seq}（第{attempt+1}次，累计 {len(all_data)}）")
                # 每条都整页重载回本页
                if not go_to_page(page_num):
                    print("  ⚠️ 整页重载回本页失败")
                break
            else:
                print(f"  ⚠️ 第{attempt+1}次失败，整页重载后重试")
                try:
                    driver.switch_to.default_content()
                except Exception:
                    pass
                go_to_page(page_num)
                time.sleep(1)

        if not got:
            print(f"  ❌ 放弃: {seq}（已达最大尝试次数）")
            global_processed_seqs.add(seq)
            page_failed += 1

        if len(all_data) > 0 and len(all_data) % 20 == 0:
            save_data(all_data, PROGRESS_FILE, quiet=True)

        time.sleep(0.5)

    print(f"\n本页完成：成功 {page_processed}，失败 {page_failed}")

    if len(all_data) >= TARGET_COUNT:
        break

    page_num += 1
    if not go_to_page(page_num):
        print("无法翻到下一页，结束")
        break


# ========== 12. 最终保存 ==========
print(f"\n📊 抓取完成！共抓取 {len(all_data)} 条数据")
save_data(all_data)

if os.path.exists(PROGRESS_FILE):
    try:
        os.remove(PROGRESS_FILE)
    except Exception:
        pass

driver.quit()