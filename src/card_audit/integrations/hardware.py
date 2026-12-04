"""Read the backend host's resources and conservatively size GGUF deployments."""
import csv
import os
import platform
import shutil
import struct
import subprocess
from pathlib import Path

import psutil

GIB=1024**3


def hidden_process_options():
    return {'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}


def detect_gpus():
    binary=shutil.which('nvidia-smi')
    if not binary and os.name=='nt':
        candidates=[Path(os.environ.get('WINDIR','C:/Windows'))/'System32/nvidia-smi.exe',
                    Path(os.environ.get('ProgramFiles','C:/Program Files'))/'NVIDIA Corporation/NVSMI/nvidia-smi.exe']
        binary=next((str(path) for path in candidates if path.is_file()),None)
    if not binary:
        return dict(status='unknown',devices=[],message='未找到 NVIDIA 检测组件；可明确选择 CPU，其他显卡暂不提供自动部署')
    try:
        result=subprocess.run([binary,'--query-gpu=index,name,memory.total,memory.free,driver_version',
            '--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=12,**hidden_process_options())
        if result.returncode:raise ValueError('GPU 驱动检测失败')
        devices=[]
        for row in csv.reader(result.stdout.splitlines()):
            if len(row)!=5:continue
            index,name,total,free,driver=[value.strip() for value in row]
            devices.append(dict(index=int(index),name=name,total_bytes=int(float(total)*1024**2),
                available_bytes=int(float(free)*1024**2),driver=driver,backend='cuda'))
        return dict(status='available' if devices else 'unavailable',devices=devices,message='' if devices else '没有可用 NVIDIA GPU')
    except (OSError,ValueError,subprocess.SubprocessError):
        return dict(status='unknown',devices=[],message='无法读取显卡资源，请检查驱动和服务权限')


def detect_hardware(directory: Path):
    directory.mkdir(parents=True,exist_ok=True)
    result=dict(hostname=platform.node(),system=platform.platform(),architecture=platform.machine(),
                cpu=dict(name=platform.processor() or platform.machine(),cores=psutil.cpu_count(logical=False),
                         threads=psutil.cpu_count()),errors=[])
    try:
        memory=psutil.virtual_memory()
        result['memory']=dict(total_bytes=memory.total,available_bytes=memory.available)
    except (OSError,RuntimeError):
        result['memory']={};result['errors'].append('无法读取可用内存')
    try:
        disk=shutil.disk_usage(directory)
        import tempfile
        with tempfile.TemporaryFile(dir=directory) as stream:stream.write(b'check')
        result['disk']=dict(path=str(directory.resolve()),free_bytes=disk.free,writable=True)
    except OSError:
        result['disk']={};result['errors'].append('模型目录不可写或磁盘信息不可读')
    result['gpu']=detect_gpus()
    from .cann import detect_npus
    result['npu']=detect_npus()
    result['cpu_usable']=not result['errors']
    return result


def inspect_gguf(path: Path):
    path=Path(path)
    if not path.is_file() or path.suffix.lower()!='.gguf':raise ValueError('请选择审核主机上的 GGUF 模型文件')
    size=path.stat().st_size
    metadata={}
    with path.open('rb') as stream:
        def read(n):
            value=stream.read(n)
            if len(value)!=n:raise ValueError('GGUF 文件不完整')
            return value
        def number(fmt):return struct.unpack('<'+fmt,read(struct.calcsize('<'+fmt)))[0]
        def string():
            length=number('Q')
            if length>4*1024**2:raise ValueError('GGUF 字段超出支持范围')
            return read(length).decode('utf-8',errors='replace')
        formats={0:'B',1:'b',2:'H',3:'h',4:'I',5:'i',6:'f',7:'?',10:'Q',11:'q',12:'d'}
        def value(kind,depth=0):
            if depth>2:raise ValueError('GGUF 嵌套数据超出支持范围')
            if kind in formats:return number(formats[kind])
            if kind==8:return string()
            if kind==9:
                child,count=number('I'),number('Q')
                if count>2_000_000:raise ValueError('GGUF 数组超出支持范围')
                if child in formats:
                    length=count*struct.calcsize('<'+formats[child])
                    if stream.tell()+length>size:raise ValueError('GGUF 数据截断')
                    stream.seek(length,1)
                else:
                    for _ in range(count):value(child,depth+1)
                return None
            raise ValueError('不支持的 GGUF 字段类型')
        if read(4)!=b'GGUF' or number('I') not in {2,3}:raise ValueError('文件不是受支持的 GGUF 模型')
        tensors=number('Q')
        if not 0<tensors<=200_000:raise ValueError('GGUF 不包含有效模型权重张量，不能使用词表测试文件')
        count=number('Q')
        if count>100_000:raise ValueError('GGUF 元数据异常')
        for _ in range(count):
            key=string();item=value(number('I'))
            if item is not None:metadata[key]=item
        offsets=[]
        for _ in range(tensors):
            string();dimensions=number('I')
            if not 1<=dimensions<=4:raise ValueError('GGUF 张量维度异常')
            for _ in range(dimensions):
                if number('Q')<=0:raise ValueError('GGUF 张量尺寸异常')
            number('I');offsets.append(number('Q'))
        alignment=metadata.get('general.alignment',32)
        if not isinstance(alignment,int) or alignment<=0 or alignment>1024**2:raise ValueError('GGUF 对齐信息异常')
        data_start=((stream.tell()+alignment-1)//alignment)*alignment
        if any(data_start+offset>=size for offset in offsets):raise ValueError('GGUF 权重数据截断或缺失')
    if int(metadata.get('split.count',1))>1:raise ValueError('当前版本请导入单文件 GGUF，不能只部署分片中的一个文件')
    architecture=metadata.get('general.architecture','')
    def positive(key,fallback=None):
        item=metadata.get(architecture+'.'+key,fallback)
        if not isinstance(item,(int,float)) or item<=0:raise ValueError('模型缺少容量评估信息：'+key)
        return int(item)
    heads=positive('attention.head_count')
    dim=positive('embedding_length')//heads
    return dict(architecture=architecture,weight_bytes=size,layers=positive('block_count'),file_type=metadata.get('general.file_type'),
        kv_heads=positive('attention.head_count_kv',heads),key_length=positive('attention.key_length',dim),
        value_length=positive('attention.value_length',dim),max_context=positive('context_length'),
        name=metadata.get('general.name',path.stem))


def capacity(info,context,concurrency):
    if context>info['max_context']:raise ValueError('上下文长度超过模型支持上限')
    kv=info['layers']*info['kv_heads']*(info['key_length']+info['value_length'])*2*context*concurrency
    weights=info['weight_bytes']
    # FP16 KV cache plus conservative compute buffers and 25% headroom.
    return dict(weight_bytes=weights,kv_bytes=kv,required_bytes=int((weights+kv+GIB)*1.25))


def validate_resources(check,budget,device,gpu_index):
    if device not in {'cpu','cuda','cann'}:raise ValueError('未知推理设备')
    available=check.get('memory',{}).get('available_bytes')
    if available is None:raise ValueError('内存检测失败，请重新检测')
    needed=budget['required_bytes'] if device=='cpu' else max(GIB,int(budget['weight_bytes']*.25))
    if available<needed+GIB:raise ValueError('可用内存不足，请减小模型、上下文或并发')
    if device=='cuda':
        gpu=next((v for v in check.get('gpu',{}).get('devices',[]) if v['index']==gpu_index),None)
        if not gpu:raise ValueError('GPU 未检测通过，请检查驱动或明确选择 CPU')
        if gpu['available_bytes']<budget['required_bytes']:
            raise ValueError('可用显存不足，请减小模型、上下文或并发')
    if device=='cann':
        npu=check.get('npu',{})
        if not npu.get('toolkit',{}).get('ready'):raise ValueError('CANN Toolkit 环境未就绪，请检查服务器安装')
        selected=next((d for d in npu.get('devices',[]) if d['index']==gpu_index),None)
        if not selected:raise ValueError('未检测到所选昇腾 NPU，请重新检测设备')
        available=selected.get('available_bytes')
        if available is None:raise ValueError('无法读取 NPU 可用内存，请检查设备权限')
        if available<budget['required_bytes']:raise ValueError('NPU 可用内存不足，请减小模型、上下文或并发')
