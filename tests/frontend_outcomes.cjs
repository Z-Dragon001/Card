const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const context = vm.createContext({escapeHtml: value => String(value ?? ''), formatDate: v => v || '',
  riskIndicator: level => `[${level}]`,businessTypeText: v => v});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
const incomplete={rule_id:'N-A01',status:'HIT',risk_level:'LOW',summary:'部分手机号缺失',
  evidence:[{count:3,phone_count:3,threshold:3,thresholds:{low:3,medium:5,high:10},incomplete:true}]};
assert.match(context.ruleConclusionHtml(incomplete),/至少/);
assert.match(context.ruleConclusionHtml(incomplete),/待核验/);
assert.match(context.stageOpinionText({rule_results:[incomplete]}),/待核验/);
const row=context.relatedRowsHtml([{application_no:'A',is_current:true}]);
assert.match(row,/当前申请单/);
const clear=context.historyItemHtml({audit_id:'x',business_type:'NEW',application_no:'A',risk_level:'NONE',human_review:{active:true}},'BATCH','');
assert.match(clear,/\[NONE\]/);
assert.match(clear,/已人工复核/);
console.log('Frontend outcome rendering: 6 assertions passed');
