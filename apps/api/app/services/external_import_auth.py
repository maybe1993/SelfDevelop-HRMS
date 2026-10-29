"""设备签名身份与报送正文绑定；不复用浏览器Cookie认证。"""
import hashlib,hmac,re,time

def signature_string(*,source,key_id,method,path,timestamp,body):
    return '\n'.join(['HRMS-HMAC-SHA256-V1',method.upper(),path,source,key_id,timestamp,hashlib.sha256(body).hexdigest()])

def verify_external(*,source,key_id,timestamp,signature,body,secret,path,now=None):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,31}',source or ''):return False
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}',key_id or ''):return False
    if not re.fullmatch(r'[0-9a-f]{64}',signature or ''):return False
    try:ts=int(timestamp)
    except (TypeError,ValueError):return False
    if abs(int(time.time() if now is None else now)-ts)>300:return False
    value=signature_string(source=source,key_id=key_id,method='POST',path=path,timestamp=timestamp,body=body)
    return hmac.compare_digest(hmac.new(secret.encode(),value.encode(),hashlib.sha256).hexdigest(),signature)
