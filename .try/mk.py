import sys
s=open(sys.argv[1],encoding='utf-8').read()
P='env = {{ ANTHROPIC_BASE_URL = \\"http://127.0.0.1:18778\\", ANTHROPIC_API_KEY = \\"$DEEPSEEK_API_KEY\\" }}\\n\\n'
t=s.replace('\\n\\n[review]','\\n'+P+'[providers.kimi]\\nagent = \\"claude\\"\\ndaily_usd = 1.0\\nprices.\\"haiku\\" = {{ input = 1.0, cached = 0.1, output = 5.0 }}\\n'+P+'[review]',1).replace('"--to", "claude"','"--to", "kimi"')
t=t.replace('https://api.deepseek.com/user/balance','http://127.0.0.1:18778/user/balance'); assert t.count('18778')==3
open(sys.argv[2],'w',encoding='utf-8').write(t)
