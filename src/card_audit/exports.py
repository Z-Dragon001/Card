from __future__ import annotations

import csv
import io
from datetime import datetime
from zoneinfo import ZoneInfo
from xml.sax.saxutils import escape

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment

from card_audit.analytics import LABELS

RISK_LABELS={'HIGH':'高风险','MEDIUM_HIGH':'中风险','LOW':'低风险','NONE':'未发现明显风险','UNKNOWN':'未核验'}
RISK_HEADERS=['主体','分类','识别号','纳入原因','启用']


def safe_cell(value):
    value=str(value if value is not None else '')
    if value.lstrip().startswith(('=','+','-','@')):value="'"+value
    return value[:32700]+('…（内容较长，请查看系统审核详情）' if len(value)>32700 else '')


def workbook_bytes(headers,rows,title='结果'):
    book=Workbook();sheet=book.active;sheet.title=title
    sheet.append(headers)
    for row in rows:sheet.append([safe_cell(v) for v in row])
    sheet.freeze_panes='A2';sheet.auto_filter.ref=sheet.dimensions
    for cell in sheet[1]:cell.font=Font(bold=True,color='FFFFFF');cell.fill=PatternFill('solid',fgColor='175C52')
    for column in sheet.columns:
        sheet.column_dimensions[column[0].column_letter].width=min(60,max(15,len(str(column[0].value))*2+4))
        for cell in column:cell.alignment=Alignment(vertical='top',wrap_text=True)
    stream=io.BytesIO();book.save(stream);book.close();return stream.getvalue()


def export_audits(audits,title='风险申请单'):
    headers=['申请单编号','业务类型','申请单状态','申请时间','公司名称','统一社会信用代码','风险等级','当前方式审核序号',
             '审核时间','经办人意见','公司意见','操作员意见','总体审核意见','审核ID','审核方式','批次编号','规则初判等级','人工复核状态','人工认定','复核人员','复核时间','人工复核意见','出现新事实','资料核验状态','规则版本','策略快照ID','命中高风险规则数','命中中风险规则数','命中低风险规则数','待核验项数','黑名单命中','关联申请单（含当前单）']
    rows=[]
    for a in audits:
        opinions={s.stage.value:s.opinion for s in a.stage_results}
        operator_stage=next((s for s in a.stage_results if s.stage=='OPERATOR'),None)
        if operator_stage and operator_stage.operator_results:
            opinions['OPERATOR']='\n'.join(f'操作员{o.sequence} {o.name}：{o.opinion}' for o in operator_stage.operator_results)
        rows.append([a.application_no,LABELS[a.business_type.value],a.application_status,
            a.application_time.isoformat(sep=' ') if a.application_time else '',a.company_name,a.unified_social_credit_code,
            RISK_LABELS[a.risk_level.value],a.origin_sequence,a.created_at.astimezone(ZoneInfo('Asia/Shanghai')).isoformat(),
            opinions.get('AGENT',''),opinions.get('COMPANY',''),opinions.get('OPERATOR',''),a.summary.risk_summary,a.audit_id,
            '历史批量审核' if a.origin=='BATCH' else '实时辅助审核',a.job_id,
            RISK_LABELS[(a.computed_risk_level or a.risk_level).value],
            '已人工复核' if a.human_review.get('active') else '已撤销' if a.human_review else '未人工复核',
            a.human_review.get('decision',''),a.human_review.get('reviewer',''),a.human_review.get('created_at',''),
            a.human_review.get('comment',''),'是' if a.human_review.get('new_facts') else '否',
            '历史核验情况待确认' if a.verification_status=='HISTORY_UNKNOWN' else '待核验' if a.verification_status=='PENDING' else '已完成',a.rule_set_version,a.policy_snapshot_id,
            a.risk_counts.get('HIGH',0),a.risk_counts.get('MEDIUM_HIGH',0),a.risk_counts.get('LOW',0),a.risk_counts.get('pending',0),
            '是' if any(r.source=='RISK_LIST' and r.status=='HIT' for r in a.rule_results) else '否',
            '; '.join(sorted({str(row['application_no']) for r in a.rule_results if r.status=='HIT' for e in r.evidence for row in e.get('related_applications',[])}))])
    data=workbook_bytes(headers,rows,title)
    book=load_workbook(io.BytesIO(data));sheet=book.create_sheet('规则命中明细')
    sheet.append(['申请单编号','业务类型','审核ID','规则编号','规则名称','审核阶段','对应人员','规则初判等级','去重计数','三级阈值','资料缺失','关联申请单（当前单标注）'])
    for a in audits:
        for rule in a.rule_results:
            for f in rule.stage_findings or [rule]:
                if f.status!='HIT':continue
                evidence=next((e for e in f.evidence if 'count' in e),{})
                sheet.append([safe_cell(v) for v in [a.application_no,LABELS[a.business_type.value],a.audit_id,
                    rule.rule_id,rule.rule_name,str(getattr(f,'stage','')),getattr(f,'subject_ref',''),
                    RISK_LABELS[f.risk_level.value],evidence.get('count',''),str(evidence.get('thresholds',{})),
                    '是' if any(e.get('incomplete') for e in f.evidence) else '否',
                    '; '.join(str(row['application_no'])+('（当前申请单）' if row.get('is_current') else '') for row in evidence.get('related_applications',[]))]])
    sheet.freeze_panes='A2';sheet.auto_filter.ref=sheet.dimensions
    for col in sheet.columns:sheet.column_dimensions[col[0].column_letter].width=23
    stream=io.BytesIO();book.save(stream);book.close();return stream.getvalue()


def read_risk_upload(filename,content):
    if len(content)>10*1024*1024:raise ValueError('文件大小不能超过10MB')
    if filename.lower().endswith('.csv'):
        try:raw=content.decode('utf-8-sig')
        except UnicodeDecodeError:raw=content.decode('gb18030')
        rows=list(csv.reader(io.StringIO(raw)))
    elif filename.lower().endswith('.xlsx'):
        try:
            book=load_workbook(io.BytesIO(content),read_only=True,data_only=True)
            rows=list(book.active.values);book.close()
        except Exception as exc:raise ValueError('无法读取Excel，请使用.xlsx格式') from exc
    else:raise ValueError('支持.xlsx或.csv文件')
    if not rows:raise ValueError('文件为空')
    aliases={'主体':'subject','用户主体':'subject','地区主体':'subject','公司主体':'subject','姓名':'subject','公司名称':'subject',
        '分类':'category','用户分类':'category','地区分类':'category','主体分类':'category','识别号':'identifier',
        '证件号':'identifier','证件/识别号':'identifier','证件号码':'identifier','统一社会信用代码':'identifier',
        '地区编码':'identifier','纳入原因':'reason','原因':'reason','启用':'enabled','状态':'enabled'}
    headers=[aliases.get(str(v).strip(),str(v).strip()) for v in rows[0]]
    if 'subject' not in headers:raise ValueError('缺少主体列，请下载导入模板')
    if len(rows)>50001:raise ValueError('单次导入最多50000条')
    return [dict(zip(headers,row)) for row in rows[1:] if any(v is not None and str(v).strip() for v in row)]


def report_pdf(report):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle
    from reportlab.lib.pagesizes import A4
    pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
    stream=io.BytesIO();document=SimpleDocTemplate(stream,pagesize=A4,leftMargin=44,rightMargin=44,topMargin=48,bottomMargin=44,
        title='制卡业务统计分析报告',author='辅助制卡系统 A')
    title=ParagraphStyle('title',fontName='STSong-Light',fontSize=21,leading=29,textColor=colors.HexColor('#145c50'),spaceAfter=14)
    body=ParagraphStyle('body',fontName='STSong-Light',fontSize=10.5,leading=18,spaceAfter=10,wordWrap='CJK',alignment=TA_LEFT)
    small=ParagraphStyle('small',parent=body,fontSize=9,leading=14,textColor=colors.HexColor('#64766e'))
    created=datetime.fromisoformat(report['created_at']).strftime('%Y-%m-%d %H:%M')
    generator='模型分析' if report['generated_by'].startswith('llm:') else '统计分析'
    story=[Paragraph('制卡业务统计分析报告',title),Paragraph(escape(f"生成时间：{created}　来源：{generator}"),small)]
    f=report['statistics']['filters']
    story.append(Paragraph(escape(f"趋势范围：{f['date_from']} 至 {f['date_to']}；概览为全量数据。"),small))
    for paragraph in report['report'].splitlines():
        if paragraph.strip():story.append(Paragraph(escape(paragraph),body))
    table=[['业务','申请量','已处理','完成率','高风险','今日申请']]
    for o in report['statistics']['overview']:
        table.append([o['label'],str(o['applications']),str(o['completed']),f"{o['completion_rate']:.1f}%",str(o['high_risk']),str(o['today_applications'])])
    table=[[Paragraph(escape(v),small) for v in row] for row in table]
    grid=Table(table,colWidths=[65,75,75,75,75,90],repeatRows=1)
    grid.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#e9f3ef')),
        ('LINEBELOW',(0,0),(-1,0),1,colors.HexColor('#145c50')),('VALIGN',(0,0),(-1,-1),'TOP'),
        ('BOTTOMPADDING',(0,0),(-1,-1),8)]))
    story.extend([Spacer(1,12),grid])
    def footer(canvas,doc):
        canvas.setFont('STSong-Light',9);canvas.setFillColor(colors.HexColor('#64766e'))
        canvas.drawString(44,25,'辅助制卡系统 A · 业务分析');canvas.drawRightString(A4[0]-44,25,str(doc.page))
    document.build(story,onFirstPage=footer,onLaterPages=footer)
    return stream.getvalue()
