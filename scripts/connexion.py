"""Fenêtre locale : identifiants enregistrés sans passage par navigateur ni journaux."""
import os, pathlib, secrets, subprocess, tempfile, tkinter as tk
from tkinter import messagebox
rootdir=pathlib.Path(__file__).resolve().parent.parent
path=rootdir/'.env'
window=tk.Tk(); window.title('GPU-Studio — connexion sécurisée'); window.geometry('590x285'); window.resizable(False,False)
tk.Label(window,text='Connexion locale GPU-Studio',font=('Segoe UI',14,'bold')).pack(pady=(14,3))
tk.Label(window,text='Les clés restent sur ce PC. Laissez vide un service à connecter plus tard.').pack(pady=(0,8))
fields={}
for key,label in [('CLOUDFLARE_API_TOKEN','Jeton API Cloudflare'),('SALAD_API_KEY','Clé API SaladCloud')]:
 row=tk.Frame(window); row.pack(fill='x',padx=20,pady=5)
 tk.Label(row,text=label,width=22,anchor='w').pack(side='left'); entry=tk.Entry(row,show='•');entry.pack(side='left',fill='x',expand=True);fields[key]=entry

def save():
 vals={k:e.get().strip() for k,e in fields.items() if e.get().strip()}
 if not vals: messagebox.showwarning('GPU-Studio','Renseignez au moins une clé.');return
 if any('\n' in v or '\r' in v or '\x00' in v for v in vals.values()): messagebox.showerror('GPU-Studio','Clé invalide.');return
 temp=None
 try:
  old={}
  if path.exists():
   old=dict(line.split('=',1) for line in path.read_text(encoding='utf-8').splitlines() if '=' in line and not line.startswith('#'))
  old.update(vals); old.setdefault('GUARD_TOKEN',secrets.token_urlsafe(48))
  fd,temp=tempfile.mkstemp(prefix='.gpu-secret-',dir=rootdir);os.close(fd)
  if os.name=='nt':
   username=subprocess.check_output(['whoami'],text=True,creationflags=subprocess.CREATE_NO_WINDOW).strip()
   subprocess.run(['icacls',temp,'/inheritance:r','/grant:r',username+':(F)'],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
  else: os.chmod(temp,0o600)
  with open(temp,'w',encoding='utf-8',newline='\n') as f:
   for k,v in old.items(): f.write(k+'='+v+'\n')
  os.replace(temp,path);temp=None
  messagebox.showinfo('GPU-Studio','Identifiants enregistrés localement. Vous pouvez fermer cette fenêtre.');window.destroy()
 except Exception:
  if temp:
   try: os.unlink(temp)
   except OSError: pass
  messagebox.showerror('GPU-Studio','Enregistrement impossible. Aucune clé n’a été affichée.')
tk.Button(window,text='Enregistrer sur ce PC',command=save,padx=15,pady=5).pack(pady=15)
tk.Label(window,text='Ne collez jamais ces clés dans la conversation.',fg='#555').pack()
window.mainloop()
