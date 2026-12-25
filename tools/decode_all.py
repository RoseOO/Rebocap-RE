import sys, time, json
sys.path.insert(0, r'C:\Users\Games\AppData\Local\Temp\opencode\rebocap-fw\pylibs313')
import frida
PID=int(sys.argv[1])
pycode = r'''
import sys, os, traceback
out = open(r"C:\Users\Games\AppData\Local\Temp\opencode\rebocap-fw\decode_log.txt", "w", encoding="utf-8")
def w(x):
    out.write(str(x)+"\n"); out.flush()
try:
    import drive.ddm as ddm
    D=ddm.DDM
    src=r"C:\Program Files (x86)\Rebocap\data\data"
    dst=r"C:\Users\Games\AppData\Local\Temp\opencode\rebocap-fw\decoded"
    os.makedirs(dst, exist_ok=True)
    for name in ["firm_7","firm_15","firm_16","firm_18","host_firm_7","host_firm_9"]:
        p=os.path.join(src,name)
        if not os.path.exists(p):
            w(name+" missing"); continue
        raw=open(p,"rb").read()
        try:
            r=D.decode_file_from_bytes(raw)
            w("="*60); w(name+" rawlen="+str(len(raw))+" result type="+repr(type(r))+" len="+str(len(r) if hasattr(r,"__len__") else None))
            if isinstance(r,tuple):
                for i,e in enumerate(r):
                    if isinstance(e,(bytes,bytearray)):
                        w("  [%d] bytes len=%d head=%s"%(i,len(e),bytes(e[:32]).hex()))
                    else:
                        w("  [%d] %r %r"%(i,type(e),repr(e)[:300]))
                data=r[0]
            else:
                w("  value "+repr(r)[:500]); data=r
            if isinstance(data,(bytes,bytearray)):
                open(os.path.join(dst,name+".bin"),"wb").write(bytes(data))
                w("  wrote "+name+".bin")
        except Exception:
            w(name+" ERR "+traceback.format_exc())
except Exception:
    w(traceback.format_exc())
out.close()
'''
js = r'''
function run(){
 var mod=Process.getModuleByName('python38.dll');
 var ge=new NativeFunction(mod.findExportByName('PyGILState_Ensure'),'int',[]);
 var gr=new NativeFunction(mod.findExportByName('PyGILState_Release'),'void',['int']);
 var rs=new NativeFunction(mod.findExportByName('PyRun_SimpleStringFlags'),'int',['pointer','pointer']);
 var s=Memory.allocUtf8String(%s);
 var st=ge(); var r=rs(s,ptr(0)); gr(st);
 send({result:r});
}
run();
''' % json.dumps(pycode)
s=frida.attach(PID).create_script(js)
s.on('message', lambda m,d: print('MSG',m))
s.load(); time.sleep(10)
