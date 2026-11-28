# -*- coding: utf-8 -*-
"""gq/secrets_local.py 模板 —— 复制为 gq/secrets_local.py 再填真值（该文件已 gitignore）。

三级回退：env GQ_SECRET / GQ_ACCESS_CODE → 本文件 → gq/auth.py 的占位符 CHANGE_ME。
属性名必须与 gq/auth.py 的模块常量同名（SECRET / ACCESS_CODE）。

- ACCESS_CODE：进站口令。出现在分享链接 ?k= 里，给 16 位以上随机串（hex/字母数字皆可）。
- SECRET：通行证签名密钥。改它 = 所有已发通行证失效（积分/图鉴/账号绑定全断），
  部署时配一次之后不要动；常规「换口令」只改 ACCESS_CODE。
- 本机跑测试/隔离实例不配也能用：所有端一起回退到占位符，行为自洽（但等于没有门，
  别拿占位符对外部署）。
"""
SECRET = "CHANGE_ME"
ACCESS_CODE = "CHANGE_ME"
