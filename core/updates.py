"""User-triggered GitHub release checks. No auto download or execution."""
import json
import re
from urllib.request import Request, urlopen

VERSION = "2.2.1"


def version_tuple(text):
    match = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?",text.strip())
    if not match:
        return None
    return tuple(int(v or 0) for v in match.groups())


def check_release():
    req = Request("https://api.github.com/repos/LE-m76/Nebula-Monitor/releases/latest",
                  headers={"User-Agent":"Nebula-Monitor/"+VERSION,"Accept":"application/vnd.github+json"})
    try:
        with urlopen(req,timeout=15) as f:
            data = json.load(f)
    except Exception as exc:
        if getattr(exc,'code',None)==404:
            return dict(tag="暂无正式发布版本",body="仓库尚未创建正式 Release。",url="",new=False)
        raise
    remote = version_tuple(data.get('tag_name',''))
    url = data.get('html_url','')
    if not url.startswith('https://github.com/LE-m76/Nebula-Monitor/releases/'):
        url = ""
    return dict(tag=data.get('tag_name','未知版本'),body=data.get('body','') or '暂无更新说明',url=url,
                new=bool(remote and remote>version_tuple(VERSION)))
