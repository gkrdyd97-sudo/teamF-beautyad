"""예시 .env의 placeholder만 난수로 교체. 기존 토큰은 덮어쓰지 않는다."""
from pathlib import Path
from secrets import token_urlsafe
def main():
    p=Path(".env")
    if not p.exists(): p.write_text(Path(".env.example").read_text())
    lines=p.read_text().splitlines()
    result=[]
    for line in lines:
        if "=" in line and not line.startswith("#"):
            key,val=line.split("=",1)
            if val.startswith("replace-with-"):
                line=key+"="+token_urlsafe(32)
        result.append(line)
    p.write_text("\n".join(result)+"\n")
    p.chmod(0o600)
    print("로컬 .env 준비 완료. 값을 출력하지 않습니다.")
if __name__=="__main__": main()
