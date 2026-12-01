import asyncio,json,os,time,wave,sys,aiohttp
TOK=os.environ.get("JARVIS_VOICE_TOKEN") or open(os.path.join(os.environ.get("JC_HOME", os.path.expanduser("~/jarvis-control")), "state/voice-token")).read().strip()
URL=os.environ.get("JARVIS_VOICE_URL", "ws://127.0.0.1:18831/live")
async def one(wav,equipo="BANCO"):
    w=wave.open(wav,'rb'); pcm=w.readframes(w.getnframes()); dur=len(pcm)/2/16000.0
    oido=dicho="";outb=0;t_fin=None;t_first=None
    try:
        async with aiohttp.ClientSession() as s:
            ws=await s.ws_connect(URL,max_msg_size=0,heartbeat=20)
            await ws.send_str(json.dumps({"tipo":"hola","token":TOK,"equipo":equipo,"vad":"cliente"}))
            m=await asyncio.wait_for(ws.receive(),15)
            if json.loads(m.data).get("tipo")!="listo": return {"wav":wav,"err":"no listo"}
            async def feed():
                nonlocal t_fin
                await ws.send_str(json.dumps({"tipo":"voz_inicio"}))
                for i in range(0,len(pcm),1280):
                    await ws.send_bytes(pcm[i:i+1280]); await asyncio.sleep(0.040)
                await ws.send_str(json.dumps({"tipo":"voz_fin"})); t_fin=time.time()
            t=asyncio.create_task(feed()); tend=time.time()+dur+16
            while time.time()<tend:
                try: mm=await asyncio.wait_for(ws.receive(),2)
                except asyncio.TimeoutError: continue
                except Exception: break
                if mm.type==aiohttp.WSMsgType.BINARY:
                    outb+=len(mm.data)
                    if t_first is None and t_fin: t_first=time.time()
                elif mm.type==aiohttp.WSMsgType.TEXT:
                    e=json.loads(mm.data)
                    if e.get("tipo")=="oido": oido=e.get("texto","")
                    elif e.get("tipo")=="dicho": dicho=e.get("texto","")
            t.cancel()
            await ws.close()
    except Exception as e:
        return {"wav":wav.split("/")[-1],"err":str(e)[:60]}
    lat=(t_first-t_fin) if (t_first and t_fin) else None
    return {"wav":wav.split("/")[-1],"dur":round(dur,1),"oido":oido.strip(),"dicho":dicho.strip(),
            "outb":outb,"lat":round(lat,2) if lat else None}
async def main():
    wavs=sys.argv[1:]
    fails=0
    for wav in wavs:
        r=await one(wav)
        print(json.dumps(r,ensure_ascii=False),flush=True)
        if (r.get("outb",0) or 0)==0: fails+=1
        else: fails=0
        if fails>=4:
            print(json.dumps({"ABORT":"4 sesiones seguidas sin respuesta (posible auth/quota) -> paro"}),flush=True); break
        await asyncio.sleep(3)
asyncio.run(main())
