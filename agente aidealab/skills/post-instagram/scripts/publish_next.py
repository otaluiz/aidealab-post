#!/usr/bin/env python3
"""
Publica o próximo conteúdo aprovado no Instagram.
Fila vive versionada no repo (skills/post-instagram/queue/), commitada pelo
fluxo de aprovação -- assim local e GitHub Actions leem a mesma fonte, sem
depender do Google Drive sincronizado (que só existe nesta máquina).
Lê credenciais de variáveis de ambiente (ou de um .env.local ao lado do script,
pra rodar local sem precisar setar env var na mão).
Fila mistura dois formatos, na mesma ordem Dia1, Dia2, Dia3...:
  - 01-Imagem/DiaN-slug.png + DiaN-slug.metadata.json (sidecar, imagem única)
  - 02-carrossel/DiaN-slug/metadata.json + slides (pasta, carrossel)
Publica no máximo 1 item por execução, nunca duas vezes no mesmo dia.
"""

import os
import re
import sys
import json
import time
import tempfile
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Optional, Dict, Any, List

import requests

SCRIPT_DIR = Path(__file__).resolve().parent
ENV_FILE = SCRIPT_DIR.parent.parent.parent / "automation" / ".env.local"

QUEUE_ROOT = SCRIPT_DIR.parent / "queue"

GRAPH_API_VERSION = "v22.0"
GRAPH_API_HOST = "https://graph.facebook.com"
SUPABASE_PROJECT_ID = "jrfjjpxjkpvuvvycyryj"
SUPABASE_URL = f"https://{SUPABASE_PROJECT_ID}.supabase.co"
SUPABASE_BUCKET = "ig-publish"

DIA_RE = re.compile(r"Dia(\d+)([a-z]?)", re.IGNORECASE)


def repair_mojibake(s: str) -> str:
    """Undoes a cp1252<->utf-8 double-encoding round trip (e.g. 'nÃ£o' -> 'não').
    Clean text fails the round trip and is returned unchanged."""
    cur = s
    for _ in range(3):
        try:
            nxt = cur.encode("cp1252").decode("utf-8")
        except (UnicodeDecodeError, UnicodeEncodeError):
            break
        if nxt == cur:
            break
        cur = nxt
    return cur


# Ã/Â seguidos de byte de continuação UTF-8 lido como cp1252 ('Ã£', 'Ã©', 'Â·'), ou 'â€'.
# 'Ã'/'Â' sozinhos são letras legítimas em maiúsculas (REVISÃO, CONSTÂNCIA).
MOJIBAKE_RE = re.compile("[ÃÂ][\u00a0-\u00bf€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ]|â€")


def has_mojibake(s: str) -> bool:
    return bool(MOJIBAKE_RE.search(s))


def load_env_file(path: Path) -> None:
    """Carrega KEY=VALUE de um .env.local pras env vars do processo, se ainda não setadas."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


load_env_file(ENV_FILE)

INSTAGRAM_ACCESS_TOKEN = os.getenv("INSTAGRAM_ACCESS_TOKEN")
INSTAGRAM_BUSINESS_ACCOUNT_ID = os.getenv("INSTAGRAM_BUSINESS_ACCOUNT_ID")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")


def dia_key(name: str):
    m = DIA_RE.search(name)
    if not m:
        return (9999, "")
    return (int(m.group(1)), m.group(2).lower())


def check_credentials():
    missing = [
        n
        for n, v in [
            ("INSTAGRAM_ACCESS_TOKEN", INSTAGRAM_ACCESS_TOKEN),
            ("INSTAGRAM_BUSINESS_ACCOUNT_ID", INSTAGRAM_BUSINESS_ACCOUNT_ID),
            ("SUPABASE_SERVICE_ROLE_KEY", SUPABASE_SERVICE_ROLE_KEY),
        ]
        if not v
    ]
    if missing:
        print(f"[ERROR] Credenciais faltando: {', '.join(missing)}")
        sys.exit(1)


def test_access() -> bool:
    url = f"{GRAPH_API_HOST}/{GRAPH_API_VERSION}/me/accounts"
    try:
        resp = requests.get(url, params={"access_token": INSTAGRAM_ACCESS_TOKEN}, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        if data.get("data"):
            print(f"[OK] Acesso confirmado. Contas: {len(data['data'])}")
            return True
        print("[ERROR] System User sem acesso à conta.")
        return False
    except Exception as e:
        print(f"[ERROR] Erro ao testar acesso: {e}")
        return False


def load_queue() -> List[Dict[str, Any]]:
    """Escaneia 01-Imagem (sidecar) e 02-carrossel (pasta) de todas as FILA-SEMANA-*."""
    items = []
    for fila in sorted(QUEUE_ROOT.glob("FILA-SEMANA-*")):
        imagem_dir = fila / "01-Imagem"
        if imagem_dir.exists():
            for meta_file in imagem_dir.glob("*.metadata.json"):
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8-sig"))
                except Exception as e:
                    print(f"[WARN] {meta_file.name}: {e}")
                    continue
                label = meta_file.name[: -len(".metadata.json")]
                items.append(
                    {
                        "kind": "imagem",
                        "sort_key": dia_key(label),
                        "meta_path": meta_file,
                        "folder": imagem_dir,
                        "metadata": meta,
                        "label": label,
                    }
                )
        carrossel_dir = fila / "02-carrossel"
        if carrossel_dir.exists():
            for post_dir in sorted(p for p in carrossel_dir.iterdir() if p.is_dir()):
                meta_file = post_dir / "metadata.json"
                if not meta_file.exists():
                    continue
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8-sig"))
                except Exception as e:
                    print(f"[WARN] {meta_file.name}: {e}")
                    continue
                items.append(
                    {
                        "kind": "carrossel",
                        "sort_key": dia_key(post_dir.name),
                        "meta_path": meta_file,
                        "folder": post_dir,
                        "metadata": meta,
                        "label": post_dir.name,
                    }
                )
    for meta_file in sorted(QUEUE_ROOT.glob("FILA-SEMANA-*/03-reels/*/metadata.json")):
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8-sig"))
        except Exception as e:
            print(f"[WARN] {meta_file.name}: {e}")
            continue
        items.append({"kind": "reel", "sort_key": dia_key(meta_file.parent.name), "meta_path": meta_file,
                      "folder": meta_file.parent, "metadata": meta, "label": meta_file.parent.name})
    items.sort(key=lambda it: it["sort_key"])
    return items


CUIABA = ZoneInfo("America/Cuiaba")


def _cuiaba_date(postado_em: str) -> str:
    try:
        dt = datetime.fromisoformat(postado_em)
    except ValueError:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(CUIABA).date().isoformat()


def already_posted_today(items: List[Dict[str, Any]]) -> bool:
    today = datetime.now(CUIABA).date().isoformat()
    for it in items:
        postado_em = it["metadata"].get("postado_em", "")
        if postado_em and _cuiaba_date(postado_em) == today:
            print(f"[GUARD] {it['label']} já foi postado hoje ({postado_em}). Só 1 post por dia.")
            return True
    return False


ULTIMO_TIPO = QUEUE_ROOT / "_ultimo-tipo.json"  # tipo dos últimos posts (sobrevive ao arquivamento dos postados)


def tem_personagem(it: Dict[str, Any]) -> bool:
    return bool(it["metadata"].get("personagem"))


def find_next(items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Próximo pendente: primeiro os de tendência do nicho (fonte_tendencia), depois os demais;
    dentro disso, 2 posts com personagem para 1 com imagem de banco (personagem converte mais)."""
    pendentes = [it for it in items if not it["metadata"].get("postado", False)]
    if not pendentes:
        return None
    # reel e carrossel alternam; sem item aprovado do tipo da vez, publica o outro para não perder o dia
    reels = [it for it in pendentes if it["kind"] == "reel"]
    outros = [it for it in pendentes if it["kind"] != "reel"]
    if reels and (not outros or ultimo_formato() != "reel"):
        return next((it for it in reels if it["metadata"].get("fonte_tendencia")), reels[0])
    pendentes = outros
    tendencia = [it for it in pendentes if it["metadata"].get("fonte_tendencia")]
    pendentes = tendencia or pendentes
    quer_personagem = ultimos_tipos()[-2:] != [True, True]
    return next((it for it in pendentes if tem_personagem(it) == quer_personagem), pendentes[0])


def ultimos_tipos() -> List[bool]:
    """personagem (True/False) dos últimos posts, do mais antigo ao mais novo."""
    try:
        d = json.loads(ULTIMO_TIPO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return d.get("historico") or [bool(d.get("personagem"))]


def ultimo_formato() -> str:
    """Formato do último post: "reel" ou "carrossel" (arquivo sem o campo = carrossel)."""
    try:
        return json.loads(ULTIMO_TIPO.read_text(encoding="utf-8")).get("formato") or "carrossel"
    except (OSError, ValueError):
        return "carrossel"


def upload_to_supabase(image_path: Path) -> Optional[str]:
    try:
        from supabase import create_client

        supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
        image_bytes = image_path.read_bytes()
        ext = image_path.suffix.lower() or ".png"
        content_type = "video/mp4" if ext == ".mp4" else "image/png"
        remote_path = f"{datetime.now().strftime('%Y%m%d')}/{image_path.stem}_{datetime.now().strftime('%H%M%S')}{ext}"
        supabase.storage.from_(SUPABASE_BUCKET).upload(
            remote_path, image_bytes, {"contentType": content_type}
        )
        url = f"{SUPABASE_URL}/storage/v1/object/public/{SUPABASE_BUCKET}/{remote_path}"
        print(f"  [OK] {image_path.name} -> Supabase")
        return url
    except Exception as e:
        print(f"[ERROR] Supabase upload falhou ({image_path.name}): {e}")
        return None


def raise_checked(resp: requests.Response) -> None:
    """Como resp.raise_for_status(), mas loga o corpo (a Graph API só explica o erro ali)."""
    if resp.ok:
        return
    print(f"[ERROR] {resp.status_code} {resp.request.method} {resp.url}: {resp.text[:500]}")
    resp.raise_for_status()


def wait_for_container_ready(container_id: str, timeout_s: int = 90, poll_s: int = 3) -> bool:
    """Espera um media container chegar em status_code=FINISHED antes do media_publish
    -- a Graph API rejeita a publicação com 400 se o container ainda está processando."""
    url = f"{GRAPH_API_HOST}/{GRAPH_API_VERSION}/{container_id}"
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        resp = requests.get(
            url, params={"fields": "status_code", "access_token": INSTAGRAM_ACCESS_TOKEN}, timeout=30
        )
        raise_checked(resp)
        status = resp.json().get("status_code")
        if status == "FINISHED":
            return True
        if status in ("ERROR", "EXPIRED"):
            det = requests.get(url, params={"fields": "status", "access_token": INSTAGRAM_ACCESS_TOKEN}, timeout=30).json()
            print(f"[ERROR] Container {container_id} status={status}: {det.get('status')}")
            return False
        time.sleep(poll_s)
    print(f"[ERROR] Container {container_id} não ficou pronto em {timeout_s}s")
    return False


def publish_image(image_url: str, caption: str, ig_account_id: str) -> Optional[str]:
    media_url = f"{GRAPH_API_HOST}/{GRAPH_API_VERSION}/{ig_account_id}/media"
    resp = requests.post(
        media_url,
        json={"image_url": image_url, "caption": caption, "access_token": INSTAGRAM_ACCESS_TOKEN},
        timeout=30,
    )
    raise_checked(resp)
    media_id = resp.json().get("id")
    if not media_id:
        print(f"[ERROR] Sem media_id: {resp.json()}")
        return None

    if not wait_for_container_ready(media_id):
        return None

    publish_url = f"{GRAPH_API_HOST}/{GRAPH_API_VERSION}/{ig_account_id}/media_publish"
    resp = requests.post(
        publish_url,
        json={"creation_id": media_id, "access_token": INSTAGRAM_ACCESS_TOKEN},
        timeout=30,
    )
    raise_checked(resp)
    return resp.json().get("id")


def publish_carousel(child_urls: List[str], caption: str, ig_account_id: str) -> Optional[str]:
    """Filhos .mp4 viram itens VIDEO (carrossel animado da criar-motion); o resto, imagem."""
    media_url = f"{GRAPH_API_HOST}/{GRAPH_API_VERSION}/{ig_account_id}/media"
    child_ids = []
    tem_video = any(u.endswith(".mp4") for u in child_urls)
    for url in child_urls:
        item = {"media_type": "VIDEO", "video_url": url} if url.endswith(".mp4") else {"image_url": url}
        resp = requests.post(
            media_url,
            json={**item, "is_carousel_item": True, "access_token": INSTAGRAM_ACCESS_TOKEN},
            timeout=30,
        )
        raise_checked(resp)
        media_id = resp.json().get("id")
        if not media_id:
            print(f"[ERROR] Slide sem media_id: {resp.json()}")
            return None
        child_ids.append(media_id)
        print(f"  [OK] slide -> {media_id}")

    for media_id in child_ids:
        # vídeo leva minutos para processar no Instagram
        if not wait_for_container_ready(media_id, timeout_s=600 if tem_video else 90, poll_s=10 if tem_video else 3):
            return None

    resp = requests.post(
        media_url,
        json={
            "media_type": "CAROUSEL",
            "children": child_ids,
            "caption": caption,
            "access_token": INSTAGRAM_ACCESS_TOKEN,
        },
        timeout=30,
    )
    raise_checked(resp)
    carousel_id = resp.json().get("id")
    if not carousel_id:
        print(f"[ERROR] Sem carousel_id: {resp.json()}")
        return None

    if not wait_for_container_ready(carousel_id, timeout_s=600 if tem_video else 90, poll_s=10 if tem_video else 3):
        return None

    publish_url = f"{GRAPH_API_HOST}/{GRAPH_API_VERSION}/{ig_account_id}/media_publish"
    resp = requests.post(
        publish_url,
        json={"creation_id": carousel_id, "access_token": INSTAGRAM_ACCESS_TOKEN},
        timeout=30,
    )
    raise_checked(resp)
    return resp.json().get("id")


def token_drive() -> str:
    token = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": os.environ["GOOGLE_DRIVE_CLIENT_ID"],
            "client_secret": os.environ["GOOGLE_DRIVE_CLIENT_SECRET"],
            "refresh_token": os.environ["GOOGLE_DRIVE_REFRESH_TOKEN"],
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    raise_checked(token)
    return token.json()["access_token"]


def baixar_do_drive(file_id: str, destino: Path) -> None:
    """Baixa o vídeo original do Drive (API REST, sem depender das libs do Google neste job)."""
    access_token = token_drive()
    with requests.get(
        f"https://www.googleapis.com/drive/v3/files/{file_id}",
        params={"alt": "media"},
        headers={"Authorization": f"Bearer {access_token}"},
        stream=True,
        timeout=300,
    ) as resp:
        raise_checked(resp)
        with destino.open("wb") as f:
            for bloco in resp.iter_content(1024 * 1024):
                f.write(bloco)


LIMITE_STORAGE_MB = 49  # o bucket do Supabase aceita até 50 MB por arquivo


def publicar_container(media_id: str, ig_account_id: str) -> Optional[str]:
    if not wait_for_container_ready(media_id, timeout_s=600, poll_s=10):
        return None
    resp = requests.post(
        f"{GRAPH_API_HOST}/{GRAPH_API_VERSION}/{ig_account_id}/media_publish",
        json={"creation_id": media_id, "access_token": INSTAGRAM_ACCESS_TOKEN},
        timeout=60,
    )
    raise_checked(resp)
    return resp.json().get("id")


def publish_reel_por_url(video: Path, capa_url: Optional[str], caption: str, ig_account_id: str) -> Optional[str]:
    """Reel por URL pública (vídeo original no Storage, apagado depois). Funciona mesmo quando o upload direto da Meta recusa."""
    remoto = f"reels/_postando/{video.stem}-{datetime.now().strftime('%H%M%S')}.mp4"
    base = f"{SUPABASE_URL}/storage/v1"
    with video.open("rb") as f:
        up = requests.post(f"{base}/object/{SUPABASE_BUCKET}/{remoto}", data=f, timeout=900,
                           headers={"Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}", "Content-Type": "video/mp4", "x-upsert": "true"})
    raise_checked(up)
    try:
        dados = {"media_type": "REELS", "video_url": f"{base}/object/public/{SUPABASE_BUCKET}/{remoto}", "caption": caption,
                 "share_to_feed": True, "access_token": INSTAGRAM_ACCESS_TOKEN}
        if capa_url:
            dados["cover_url"] = capa_url
        resp = requests.post(f"{GRAPH_API_HOST}/{GRAPH_API_VERSION}/{ig_account_id}/media", json=dados, timeout=60)
        raise_checked(resp)
        return publicar_container(resp.json()["id"], ig_account_id)
    finally:
        requests.delete(f"{base}/object/{SUPABASE_BUCKET}/{remoto}", headers={"Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}"}, timeout=60)


def publish_reel_por_drive(file_id: str, capa_url: Optional[str], caption: str, ig_account_id: str) -> Optional[str]:
    """Expõe o original do Drive só durante o processamento da Meta, sem recompressão."""
    access_token = token_drive()
    headers = {"Authorization": f"Bearer {access_token}"}
    permissions_url = f"https://www.googleapis.com/drive/v3/files/{file_id}/permissions"
    current = requests.get(permissions_url, params={"fields": "permissions(id,type,role)"}, headers=headers, timeout=30)
    raise_checked(current)
    public = next((p for p in current.json().get("permissions", [])
                   if p.get("type") == "anyone" and p.get("role") == "reader"), None)
    created_permission = None
    if not public:
        permission = requests.post(
            permissions_url,
            params={"fields": "id"},
            headers={**headers, "Content-Type": "application/json"},
            json={"type": "anyone", "role": "reader", "allowFileDiscovery": False},
            timeout=30,
        )
        raise_checked(permission)
        created_permission = permission.json()["id"]
    try:
        video_url = f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t"
        dados = {"media_type": "REELS", "video_url": video_url, "caption": caption,
                 "share_to_feed": True, "access_token": INSTAGRAM_ACCESS_TOKEN}
        if capa_url:
            dados["cover_url"] = capa_url
        response = requests.post(f"{GRAPH_API_HOST}/{GRAPH_API_VERSION}/{ig_account_id}/media", json=dados, timeout=60)
        raise_checked(response)
        return publicar_container(response.json()["id"], ig_account_id)
    finally:
        if created_permission:
            revoke = requests.delete(f"{permissions_url}/{created_permission}", headers=headers, timeout=30)
            if revoke.status_code not in (200, 204):
                print(f"[WARN] Não foi possível revogar a permissão temporária do Drive: {revoke.status_code}")


def publish_reel(video: Path, drive_id: str, capa_url: Optional[str], caption: str, ig_account_id: str) -> Optional[str]:
    """Reel: por URL se couber no Storage (>49 MB cai no upload direto/resumable, o original vai inteiro, sem reencode)."""
    if video.stat().st_size <= LIMITE_STORAGE_MB * 1048576:
        return publish_reel_por_url(video, capa_url, caption, ig_account_id)
    dados = {"media_type": "REELS", "upload_type": "resumable", "caption": caption, "share_to_feed": True,
             "access_token": INSTAGRAM_ACCESS_TOKEN}
    if capa_url:
        dados["cover_url"] = capa_url
    try:
        resp = requests.post(f"{GRAPH_API_HOST}/{GRAPH_API_VERSION}/{ig_account_id}/media", json=dados, timeout=60)
        raise_checked(resp)
        media_id = resp.json().get("id")
        if not media_id:
            print(f"[ERROR] Sem media_id: {resp.json()}")
            return None
        upload_url = resp.json().get("uri") or f"https://rupload.facebook.com/ig-api-upload/{GRAPH_API_VERSION}/{media_id}"
        with video.open("rb") as f:
            resp = requests.post(
                upload_url,
                headers={"Authorization": f"OAuth {INSTAGRAM_ACCESS_TOKEN}", "offset": "0", "file_size": str(video.stat().st_size),
                         "Content-Type": "application/octet-stream"},
                data=f,
                timeout=900,
            )
        raise_checked(resp)
        print(f"  [OK] {video.stat().st_size // 1048576} MB enviados ao Instagram")
        return publicar_container(media_id, ig_account_id)
    except requests.RequestException as error:
        print(f"[WARN] Upload resumível recusado ({error}). Tentando original por URL temporária do Drive.")
        return publish_reel_por_drive(drive_id, capa_url, caption, ig_account_id)


def build_caption(meta: Dict[str, Any]) -> str:
    legenda = repair_mojibake(meta.get("legenda", ""))
    tags = meta.get("hashtags", [])
    tags = repair_mojibake(tags).split() if isinstance(tags, str) else [repair_mojibake(t) for t in tags]
    # legenda.md do motor já pode terminar com as hashtags: não repetir as que já estão no texto
    ja = {w.lower() for w in legenda.split() if w.startswith("#")}
    hashtags = " ".join(t for t in tags if t.lower() not in ja)
    caption = f"{legenda}\n\n{hashtags}".strip()
    if has_mojibake(caption):
        raise ValueError(f"Legenda ainda com caracteres corrompidos após reparo: {caption[:200]!r}")
    return caption


def list_recent_media(limit: int = 5) -> None:
    """Diagnóstico: lista os últimos posts reais da conta (id, timestamp, início da legenda)."""
    url = f"{GRAPH_API_HOST}/{GRAPH_API_VERSION}/{INSTAGRAM_BUSINESS_ACCOUNT_ID}/media"
    resp = requests.get(
        url,
        params={"fields": "id,caption,timestamp,permalink", "limit": limit, "access_token": INSTAGRAM_ACCESS_TOKEN},
        timeout=30,
    )
    resp.raise_for_status()
    for item in resp.json().get("data", []):
        caption = (item.get("caption") or "").replace("\n", " ")[:80]
        print(f"[RECENT] {item.get('timestamp')}  id={item.get('id')}  {item.get('permalink')}  \"{caption}\"")


def main():
    dry_run = "--dry-run" in sys.argv
    force = "--force" in sys.argv

    print("=" * 60)
    print("Post Instagram - Publicar Próximo" + (" (DRY RUN)" if dry_run else ""))
    print("=" * 60)

    check_credentials()

    if "--list-recent" in sys.argv:
        if not test_access():
            sys.exit(1)
        list_recent_media()
        return

    items = load_queue()
    if not items:
        print("[INFO] Fila vazia (nenhum item encontrado).")
        return

    if not force and os.environ.get("GITHUB_EVENT_NAME") == "schedule":
        hora = datetime.now(CUIABA).hour
        if not 6 <= hora < 12:
            print(f"[STOP] Fora da janela de postagem (6h-12h Cuiabá; agora {hora}h). Use --force pra ignorar.")
            return
    if not force and already_posted_today(items):
        print("[STOP] Nada publicado — guarda de 1-post-por-dia ativa. Use --force pra ignorar.")
        return

    nxt = find_next(items)
    if not nxt:
        print("[INFO] Fila vazia — tudo já postado.")
        return

    print(f"[NEXT] {nxt['kind']}: {nxt['label']}")

    if not test_access():
        sys.exit(1)
    ig_account_id = INSTAGRAM_BUSINESS_ACCOUNT_ID

    meta = nxt["metadata"]
    try:
        caption = build_caption(meta)
    except ValueError as e:
        print(f"[ERROR] {e}")
        sys.exit(1)

    if dry_run:
        print(f"[DRY-RUN] Publicaria {nxt['kind']} '{nxt['label']}' com legenda:\n{caption}")
        return

    if nxt["kind"] == "imagem":
        image_path = nxt["folder"] / meta["arquivo"]
        if not image_path.exists():
            prefixed = nxt["folder"] / f"{nxt['label']}.png"
            if prefixed.exists():
                image_path = prefixed
            else:
                print(f"[ERROR] Arquivo não encontrado: {image_path} (nem {prefixed})")
                sys.exit(1)
        image_url = upload_to_supabase(image_path)
        if not image_url:
            sys.exit(1)
        post_id = publish_image(image_url, caption, ig_account_id)
    elif nxt["kind"] == "reel":
        local_video = nxt["folder"] / meta.get("video", "reel.mp4")
        if local_video.exists():
            post_id = publish_reel(local_video, meta.get("video_drive_id", ""), meta.get("capa_url"), caption, ig_account_id)
        else:
            if not meta.get("video_drive_id"):
                print(f"[ERROR] {nxt['label']} sem video_drive_id (quem grava é o sync_fila_cloud.py)")
                sys.exit(1)
            with tempfile.TemporaryDirectory() as tmp:
                video = Path(tmp) / "reel.mp4"
                baixar_do_drive(meta["video_drive_id"], video)
                post_id = publish_reel(video, meta["video_drive_id"], meta.get("capa_url"), caption, ig_account_id)
    else:
        slides = sorted(meta.get("slides", []), key=lambda s: s.get("ordem", 999))

        def subir(campo: Optional[str]) -> List[str]:
            urls = []
            # carrossel animado: capa estática (PNG do hook, aparece pronta no feed) + o hook animado em seguida
            # (a API aceita até 10 itens; carrossel de 10 slides troca o hook animado pela capa estática)
            fila = [(slide, campo) for slide in slides]
            if campo:
                fila = [(slides[0], None)] + (fila if len(fila) < 10 else fila[1:])
            for slide, c in fila:
                arquivo = (c and slide.get(c)) or slide.get("arquivo") or slide.get("nome")
                if not arquivo:
                    print(f"[ERROR] Slide sem 'arquivo'/'nome': {slide}")
                    sys.exit(1)
                path = nxt["folder"] / arquivo
                if not path.exists():
                    print(f"[ERROR] Slide não encontrado: {path}")
                    sys.exit(1)
                url = upload_to_supabase(path)
                if not url:
                    sys.exit(1)
                urls.append(url)
            return urls

        post_id = None
        # carrossel animado (slides[].video, gerado pelo motor/motion): tenta em vídeo; se o Instagram
        # recusar, cai para os PNGs aprovados da mesma pasta para não perder o dia
        if all(s.get("video") and (nxt["folder"] / s["video"]).exists() for s in slides):
            try:
                post_id = publish_carousel(subir("video"), caption, ig_account_id)
            except requests.RequestException as e:
                print(f"[WARN] Carrossel em vídeo falhou ({e}).")
            if not post_id:
                print("[WARN] Publicando os PNGs no lugar dos vídeos.")
        if not post_id:
            post_id = publish_carousel(subir(None), caption, ig_account_id)

    if not post_id:
        print("[FAIL] Publicação não completou.")
        sys.exit(1)

    meta["postado"] = True
    meta["postado_em"] = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    meta["post_id"] = post_id
    nxt["meta_path"].write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    # reel não entra na conta de personagem: ela só vale entre carrosséis
    hist = ultimos_tipos() if nxt["kind"] == "reel" else (ultimos_tipos() + [tem_personagem(nxt)])[-2:]
    ULTIMO_TIPO.write_text(json.dumps({"personagem": hist[-1] if hist else False, "historico": hist,
                                       "formato": "reel" if nxt["kind"] == "reel" else "carrossel"}), encoding="utf-8")

    print(f"\n[SUCCESS] {nxt['label']} publicado. Post ID: {post_id}")


if __name__ == "__main__":
    main()
