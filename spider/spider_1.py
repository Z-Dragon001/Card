# -*- coding: utf-8 -*-
import time
import pandas as pd
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.firefox.options import Options as FirefoxOptions

# ========== 配置 ==========
HOME_URL = "https://i.chinaport.gov.cn/deskserver/sw/deskIndex?menu_id=nrasuc"
QUERY_URL = "https://i.chinaport.gov.cn/rasucwebserver/pages/rasuc/nuraList/html/apfListRaAll.html?ngBasePath=https%3A%2F%2Fi.chinaport.gov.cn%3A443%2Frasucwebserver%2F"

APF_TYPE = "newly"
STATUS = "受理中"  # 改为"受理中"
ACCEPTANCE = "24"

TIMEOUT = 25
TARGET_COUNT = 20
MAX_RETRY_PER_PAGE = 10

# ========== Firefox驱动配置 ==========
firefox_options = FirefoxOptions()
driver = webdriver.Firefox(options=firefox_options)
wait = WebDriverWait(driver, TIMEOUT)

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
            # 注意：这里需要使用"受理中"对应的value值，可能是"1"或"processing"等
            # 如果下拉选项的value不是"受理中"，请替换为实际的值
            driver.find_element(By.XPATH, f"//option[contains(text(), '{STATUS}')]").click()
            time.sleep(0.3)
            
            select = driver.find_element(By.ID, "acceptance")
            select.click()
            time.sleep(0.3)
            driver.find_element(By.XPATH, f"//option[@value='{ACCEPTANCE}']").click()
            time.sleep(0.3)
            
            driver.find_element(By.ID, "searchBtn").click()
            
            try:
                wait.until(EC.invisibility_of_element_located((By.CLASS_NAME, "fixed-table-loading")))
            except:
                pass
            time.sleep(2)
            return True
        except Exception as e:
            print(f"设置筛选条件第{attempt+1}次尝试失败: {e}")
            time.sleep(2)
            continue
    return False

# ========== 4. 重置到列表页 ==========
def reset_to_list_page():
    """重新加载查询页面并应用筛选条件"""
    driver.get(QUERY_URL)
    time.sleep(2)
    
    try:
        wait.until(EC.presence_of_element_located((By.ID, "apfType")))
    except:
        print("⚠️ 加载查询页面失败")
        return False
    
    if not apply_filters():
        print("⚠️ 重新应用筛选失败")
        return False
    
    return True

# ========== 5. 翻到指定页 ==========
def go_to_page(target_page):
    """翻到指定页码"""
    print(f"  🔄 翻到第 {target_page} 页...")
    
    # 先重置到第一页（重新加载查询页面并应用筛选）
    if not reset_to_list_page():
        return False
    
    # 如果目标页就是第一页，直接返回
    if target_page == 1:
        print(f"  ✅ 已到达第 {target_page} 页")
        return True
    
    # 循环翻页到目标页
    for i in range(target_page - 1):
        try:
            time.sleep(1)
            
            # 找到下一页按钮
            next_btn = driver.find_element(By.XPATH, "//li[contains(@class,'page-next')]/a")
            if 'disabled' in next_btn.get_attribute('class'):
                print(f"  ⚠️ 无法翻到第 {target_page} 页，已是最后一页")
                return False
            
            driver.execute_script("arguments[0].scrollIntoView(true);", next_btn)
            time.sleep(0.5)
            driver.execute_script("arguments[0].click();", next_btn)
            time.sleep(2)
            
            # 等待加载完成
            try:
                wait.until(EC.invisibility_of_element_located((By.CLASS_NAME, "fixed-table-loading")))
            except:
                pass
            time.sleep(1)
            
        except Exception as e:
            print(f"  ⚠️ 翻页失败: {e}")
            return False
    
    print(f"  ✅ 已到达第 {target_page} 页")
    return True

# ========== 6. 获取当前页所有编号 ==========
def get_all_seqs_in_current_page():
    seqs = []
    try:
        rows = driver.find_elements(By.XPATH, "//table[@id='table']/tbody/tr")
        for row in rows:
            tds = row.find_elements(By.TAG_NAME, "td")
            if len(tds) >= 2:
                seqs.append(tds[1].text.strip())
    except:
        pass
    return seqs

# ========== 7. 提取列表页行数据 ==========
def extract_row_data(row):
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
        '制卡机构': tds[11].text.strip(),
    }

# ========== 8. 提取详情数据 ==========
def extract_detail_from_current_page():
    detail = {}
    time.sleep(1)
    
    # ---- 8.1 经办人 ----
    try:
        tab1 = driver.find_element(By.XPATH, "//div[@data-page='1']")
        driver.execute_script("arguments[0].click();", tab1)
        time.sleep(0.5)
        
        detail['经办人'] = driver.find_element(By.ID, "contactName").get_attribute("value") or ""
        detail['经办人身份证'] = driver.find_element(By.ID, "contactIdNumber").get_attribute("value") or ""
        detail['经办人电话'] = driver.find_element(By.ID, "contactMobile").get_attribute("value") or ""
    except Exception as e:
        print(f"提取经办人失败: {e}")
        detail['经办人'] = detail['经办人身份证'] = detail['经办人电话'] = ""

    # ---- 8.2 单位 + 法人 ----
    try:
        tab2 = driver.find_element(By.XPATH, "//div[@data-page='2']")
        driver.execute_script("arguments[0].click();", tab2)
        time.sleep(0.5)
        
        detail['企业地址'] = driver.find_element(By.ID, "entAddress").get_attribute("value") or ""
        detail['法定代表人姓名'] = driver.find_element(By.ID, "lawManName").get_attribute("value") or ""
        detail['法人身份证号码'] = driver.find_element(By.ID, "lawManIdNumber").get_attribute("value") or ""
        detail['法人电话'] = driver.find_element(By.ID, "lawManMobile").get_attribute("value") or ""
        try:
            detail['法人卡号'] = driver.find_element(By.ID, "legalCardNo").get_attribute("value") or ""
        except:
            detail['法人卡号'] = ""
    except Exception as e:
        print(f"提取单位/法人失败: {e}")
        detail['企业地址'] = detail['法定代表人姓名'] = detail['法人身份证号码'] = detail['法人电话'] = detail['法人卡号'] = ""

    # ---- 8.3 操作员 ----
    try:
        tab3 = driver.find_element(By.XPATH, "//div[@data-page='3']")
        driver.execute_script("arguments[0].click();", tab3)
        time.sleep(0.5)
        
        try:
            table = driver.find_element(By.ID, "legalTbale")
            rows = table.find_elements(By.XPATH, ".//tbody/tr")
            if rows:
                first_row = rows[0]
                cells = first_row.find_elements(By.TAG_NAME, "td")
                if len(cells) >= 4:
                    detail['操作员姓名'] = cells[1].text.strip()
                    detail['操作员证件号码'] = cells[3].text.strip()
                else:
                    detail['操作员姓名'] = detail['操作员证件号码'] = ""
            else:
                detail['操作员姓名'] = detail['操作员证件号码'] = ""
        except:
            detail['操作员姓名'] = detail['操作员证件号码'] = ""
        
        try:
            detail['操作员电话'] = driver.find_element(By.ID, "legalPhone").get_attribute("value") or ""
        except:
            detail['操作员电话'] = ""
        
        detail['操作员卡号'] = ""
        
    except Exception as e:
        print(f"提取操作员失败: {e}")
        detail['操作员姓名'] = detail['操作员证件号码'] = detail['操作员电话'] = detail['操作员卡号'] = ""

    # ---- 8.4 备注 ----
    try:
        tab4 = driver.find_element(By.XPATH, "//div[@data-page='4']")
        driver.execute_script("arguments[0].click();", tab4)
        time.sleep(0.5)
        detail['备注'] = driver.find_element(By.ID, "remarks").get_attribute("value") or ""
    except:
        detail['备注'] = ""

    return detail

# ========== 9. 处理单个申请单 ==========
def process_single_application(seq):
    try:
        row = driver.find_element(By.XPATH, f"//td[text()='{seq}']/parent::tr")
        base = extract_row_data(row)
        if not base:
            return None, False
        
        # ★★★ 修改：点击"继续办理"按钮，而不是"查看详情" ★★★
        # 可能的值：'continueBtn'、'continue'、'goOnBtn' 等，请根据实际情况调整
        view_btn = row.find_element(By.XPATH, ".//button[contains(@id,'continue') or contains(@id,'goOn') or contains(text(),'继续办理')]")
        driver.execute_script("arguments[0].click();", view_btn)
        time.sleep(2)
        
        detail = extract_detail_from_current_page()
        merged = {**base, **detail}
        return merged, True
        
    except Exception as e:
        print(f"  ⚠️ 处理失败: {e}")
        return None, False

# ========== 10. 保存数据 ==========
def save_data():
    if not all_data:
        print("⚠️ 没有数据可保存")
        return
    
    df = pd.DataFrame(all_data)
    cols = ['序号', '申请单编号', '统一社会信用代码', '单位名称', '申请单类型', '申请卡类型',
            '数据来源', '申请单状态', '申请时间', '制卡机构', '法人卡号', '操作员卡号',
            '经办人', '经办人身份证', '经办人电话', '企业地址', '法定代表人姓名',
            '法人身份证号码', '法人电话', '操作员姓名', '操作员证件号码', '操作员电话', '备注']
    existing = [c for c in cols if c in df.columns]
    df = df[existing]

    output_file = "2026年业务表.xlsx"
    try:
        df.to_excel(output_file, index=False)
        print(f"\n✅ 数据已保存至 {output_file}，共 {len(all_data)} 条记录")
    except PermissionError:
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        output_file = f"2026年业务表_{timestamp}.xlsx"
        df.to_excel(output_file, index=False)
        print(f"\n⚠️ 原文件被占用，已另存为 {output_file}，共 {len(all_data)} 条记录")

# ========== 11. 主抓取循环 ==========
all_data = []
page_num = 1
max_pages = 50
global_processed_seqs = set()

print(f"\n🎯 目标抓取 {TARGET_COUNT} 条数据\n")

# 先翻到第一页
if not go_to_page(1):
    print("❌ 无法加载第一页，退出")
    driver.quit()
    exit()

while page_num <= max_pages:
    # 检查是否已达到目标
    if len(all_data) >= TARGET_COUNT:
        print(f"\n🎯 已达到目标数量 {TARGET_COUNT} 条，停止抓取")
        break
    
    print(f"\n{'='*50}")
    print(f"正在处理第 {page_num} 页... (已抓取 {len(all_data)}/{TARGET_COUNT})")
    print(f"{'='*50}")
    
    # 等待表格加载
    try:
        wait.until(EC.invisibility_of_element_located((By.CLASS_NAME, "fixed-table-loading")))
    except:
        pass
    time.sleep(2)
    
    # 获取当前页所有编号
    all_seqs = get_all_seqs_in_current_page()
    if not all_seqs:
        print("当前页无数据，结束")
        break
    
    # 过滤出未处理的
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
    retry_count = 0
    
    # 处理每一条未处理的记录
    for seq in pending_seqs:
        # 每次循环前检查是否已达到目标
        if len(all_data) >= TARGET_COUNT:
            print(f"\n🎯 已达到目标数量 {TARGET_COUNT} 条，停止抓取")
            break
        
        print(f"\n正在处理: {seq} (已抓取 {len(all_data)}/{TARGET_COUNT})")
        
        result, success = process_single_application(seq)
        
        if success and result:
            all_data.append(result)
            global_processed_seqs.add(seq)
            page_processed += 1
            retry_count = 0
            print(f"  ✅ 成功: {seq}")
        else:
            print(f"  ❌ 失败: {seq}")
            global_processed_seqs.add(seq)
            retry_count += 1
        
        # ★★★ 关键修改：重置页面并回到当前页 ★★★
        print(f"  🔄 重置页面并回到第 {page_num} 页...")
        if not go_to_page(page_num):
            print("  ⚠️ 重置并翻页失败，尝试直接重置")
            if not reset_to_list_page():
                print("  ⚠️ 重置失败，尝试刷新")
                driver.refresh()
                time.sleep(3)
                apply_filters()
            # 再尝试翻到当前页
            if page_num > 1:
                go_to_page(page_num)
        
        time.sleep(1)
        
        # 如果连续失败太多，强制跳出
        if retry_count >= MAX_RETRY_PER_PAGE:
            print(f"⚠️ 连续失败 {retry_count} 次，强制翻页")
            break
    
    print(f"\n本页成功处理 {page_processed} 条记录")
    
    # 如果已达到目标，跳出循环
    if len(all_data) >= TARGET_COUNT:
        break
    
    # 翻到下一页
    page_num += 1
    if not go_to_page(page_num):
        print("无法翻到下一页，结束")
        break

# ========== 12. 最终保存 ==========
print(f"\n📊 抓取完成！共抓取 {len(all_data)} 条数据")
save_data()
driver.quit()
