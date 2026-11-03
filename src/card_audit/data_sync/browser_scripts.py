"""Confirm the response to this specific page action, never a cached table."""

QUERY_PAGE_JS = r"""
var done=arguments[arguments.length-1], target=arguments[0], size=arguments[1];
var $=window.jQuery, $t, timer, ended=false, request=null;
function finish(value) {
    if(ended)return;ended=true;clearTimeout(timer);
    if($)$(document).off('ajaxComplete.cardAuditSync ajaxSend.cardAuditSync');
    done(JSON.stringify(value));
}
try {
    if(!$ || !($t=$('#table')).length)throw new Error('no_table');
    $(document).off('ajaxComplete.cardAuditSync ajaxSend.cardAuditSync').on('ajaxSend.cardAuditSync',function(event,xhr,settings){
        if(String(settings.url || '').indexOf('/applyForm/query/apfListRa/')>=0)request=xhr;
    }).on('ajaxComplete.cardAuditSync',function(event,xhr,settings){
        if(xhr!==request)return;
        if(xhr.status===429){finish({ok:false,rate_limited:true,retry_after:xhr.getResponseHeader('Retry-After')});return;}
        if(xhr.status===401 || xhr.status===403){finish({ok:false,login:true});return;}
        if(xhr.status<200 || xhr.status>=300){finish({ok:false,error:'request_failed'});return;}
        var body;
        try {body=JSON.parse(xhr.responseText);}catch(e){finish({ok:false,login:true});return;}
        if(!body || ['0000','0'].indexOf(String(body.resultCode))<0){finish({ok:false,message:body && body.resultMessage});return;}
        var data=body.resultData, rows=data && (data.rows || data.list || data.records);
        if(!Array.isArray(rows) || !Number.isInteger(data.total) || data.total<0){finish({ok:false,error:'invalid_list'});return;}
        var opts=$t.bootstrapTable('getOptions');
        if(Number(opts.pageNumber)!==Number(target) || Number(opts.pageSize)!==Number(size)){
            finish({ok:false,error:'page_mismatch'});return;
        }
        finish({ok:true,resultCode:body.resultCode,rows:rows,total:data.total,pageNumber:target,pageSize:size});
    });
    timer=setTimeout(function(){finish({ok:false,error:'query_timeout'});},25000);
    var opts=$t.bootstrapTable('getOptions');
    if(target===1){
        if(Number(opts.pageSize)!==size || Number(opts.pageNumber)!==1)$t.bootstrapTable('refreshOptions',{pageSize:size,pageNumber:1});
        else $('#searchBtn').click();
    }else $t.bootstrapTable('selectPage',target);
}catch(e){finish({ok:false,error:'query_unavailable'});}
"""

BUSINESS_API_JS = r"""
var done=arguments[arguments.length-1],path=arguments[0],payload=arguments[1];
fetch(path,{method:'POST',headers:{'Content-Type':'application/json;charset=UTF-8'},
    body:JSON.stringify(payload),credentials:'same-origin'}).then(async function(response){
    if(response.status===429){done(JSON.stringify({ok:false,rate_limited:true,retry_after:response.headers.get('Retry-After')}));return;}
    if(response.status===401 || response.status===403){done(JSON.stringify({ok:false,login:true}));return;}
    var text=await response.text(),body;
    if(!response.ok){done(JSON.stringify({ok:false,error:'request_failed',raw:text.slice(0,1000)}));return;}
    try{body=JSON.parse(text);}catch(e){done(JSON.stringify({ok:false,login:text.indexOf('<html')>=0,raw:text.slice(0,1000)}));return;}
    done(JSON.stringify(Object.assign({},body.resultData || {},{ok:true,resultCode:body.resultCode,message:body.resultMessage})));
}).catch(function(){done(JSON.stringify({ok:false,error:'network_unavailable'}));});
"""
