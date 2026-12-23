"""Motor de renderização Cairo -> stdin do FFmpeg com cenas em paralelo e concat -c copy."""

from __future__ import annotations

import ctypes
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pipoca.render.cairo_compat import CAIRO_BACKEND, cairo, hex_to_rgb, rounded_rect, surface_bytes
from pipoca.render.cenarios import desenhar_cenario, desenhar_particulas_cenario, desenhar_vinheta
from pipoca.render.elementos import desenhar_elementos, resolver_gatilhos
from pipoca.render.easing import clamp, ease_in_out_cubic, lerp
from pipoca.render.pipoca_rig import calcular_pose_pipoca, desenhar_pipoca
from pipoca.render.primitivas import (
    OBJETOS_REGISTRY,
    ZONA_PALCO,
    desenhar_figurante,
    desenhar_legenda,
    desenhar_objeto,
    desenhar_topo,
    desenhar_zonas_seguras,
)
from pipoca.render.transicoes import aplicar_transicao
from pipoca.schema.roteiro import Cena, Fantasia, PalavraTempo, PlanoCamera, Roteiro, TransicaoTipo

WIDTH = 1080
HEIGHT = 1920
FPS = 30


@dataclass
class MetricasCena:
    cena_id: str
    quadros: int
    tempo_s: float
    ms_por_quadro: float
    pico_ram_mb: float


@dataclass
class MetricasRender:
    backend_cairo: str
    largura: int
    altura: int
    fps: int
    paralelo: int
    total_quadros: int
    duracao_video_s: float
    tempo_total_s: float
    ms_por_quadro: float
    fps_render: float
    pico_ram_mb: float
    tamanho_bytes: int
    cenas: list[MetricasCena] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _pico_ram_mb() -> float:
    """Retorna pico de memória RSS do processo atual em MB (Windows e Linux)."""
    if sys.platform == "win32":
        try:
            class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            pmc = _PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(pmc)
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            psapi = ctypes.windll.psapi
            psapi.GetProcessMemoryInfo.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_ulong,
            ]
            psapi.GetProcessMemoryInfo.restype = ctypes.c_int
            handle = k32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                return round(pmc.PeakWorkingSetSize / (1024 * 1024), 2)
        except Exception:
            return 0.0
    else:
        try:
            import resource

            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            # Linux retorna KB; macOS retorna bytes
            divisor = (1024 * 1024) if sys.platform == "darwin" else 1024
            return round(rss / divisor, 2)
        except Exception:
            return 0.0
    return 0.0


def _calcular_camera(
    planos: list[PlanoCamera],
    t: float,
    duracao: float,
    pipoca_x: float,
) -> tuple[float, float, float, float]:
    """Retorna (zoom, focus_x, focus_y, pan_x) interpolados para o instante t."""
    ativo = planos[0]
    for p in planos:
        p_fim = (p.inicio + p.duracao) if p.duracao is not None else duracao
        if p.inicio <= t <= p_fim + 0.001:
            ativo = p
            break
        if t > p_fim:
            ativo = p

    p_dur = ativo.duracao if ativo.duracao is not None else max(0.5, duracao - ativo.inicio)
    u = clamp((t - ativo.inicio) / max(0.001, p_dur))
    eu = ease_in_out_cubic(u)

    if ativo.tipo == "close_pipoca":
        z = lerp(1.0, 1.18, ease_in_out_cubic(min(1.0, u * 2.2)))
        return (z, pipoca_x * WIDTH, 1520.0, lerp(0.0, (pipoca_x - 0.5) * 70.0, eu))

    if ativo.tipo == "close_objeto":
        fx = ativo.alvo_x * WIDTH
        fy = ZONA_PALCO[0] + ativo.alvo_y * (ZONA_PALCO[1] - ZONA_PALCO[0])
        z = lerp(1.0, 1.18, ease_in_out_cubic(min(1.0, u * 2.0)))
        return (z, fx, fy, lerp(0.0, (ativo.alvo_x - 0.5) * 90.0, eu))

    if ativo.tipo == "zoom_in":
        z = lerp(1.0, 1.18, eu)
        return (z, ativo.alvo_x * WIDTH, ativo.alvo_y * HEIGHT, lerp(-20.0, 20.0, eu))

    if ativo.tipo == "zoom_out":
        z = lerp(1.18, 1.0, eu)
        return (z, ativo.alvo_x * WIDTH, ativo.alvo_y * HEIGHT, lerp(20.0, -20.0, eu))

    if ativo.tipo == "pan_esquerda":
        return (1.06, WIDTH * 0.5, HEIGHT * 0.5, lerp(55.0, -55.0, eu))

    if ativo.tipo == "pan_direita":
        return (1.06, WIDTH * 0.5, HEIGHT * 0.5, lerp(-55.0, 55.0, eu))

    # "geral": movimento orgânico sutil para nunca ficar estático
    return (1.0 + 0.025 * eu, WIDTH * 0.5, HEIGHT * 0.5, math.sin(t * 0.6) * 18.0)


def _abertura_boca_no_instante(
    t: float,
    envelope: list[float] | None,
    palavras_tempo: list[PalavraTempo],
    fps: int = FPS,
) -> float | None:
    """Calcula a abertura real da boca (0..1) a partir do envelope de áudio ou dos tempos de palavra."""
    if envelope:
        pos = t * fps
        idx0 = int(pos)
        if idx0 >= len(envelope):
            return 0.0
        idx1 = min(len(envelope) - 1, idx0 + 1)
        frac = pos - idx0
        amp = lerp(envelope[idx0], envelope[idx1], frac)
        if amp <= 0.06:
            return 0.0
        modulacao = 0.85 + 0.15 * math.sin(t * 22.0)
        return clamp(amp * modulacao, 0.0, 1.0)

    if palavras_tempo:
        for item in palavras_tempo:
            if item.inicio <= t <= item.fim:
                dur_p = max(0.03, item.fim - item.inicio)
                u = clamp((t - item.inicio) / dur_p)
                return clamp(0.18 + 0.78 * math.sin(math.pi * u), 0.1, 1.0)
            if item.inicio > t:
                break
        return 0.0

    return None


_IMAGEM_APOIO_CACHE: dict[str, cairo.ImageSurface] = {}
_FUNDO_IMG_CACHE: dict[str, cairo.ImageSurface] = {}


def _carregar_imagem_apoio(path: Path | str | None) -> cairo.ImageSurface | None:
    if not path:
        return None
    chave = str(path)
    if chave in _IMAGEM_APOIO_CACHE:
        return _IMAGEM_APOIO_CACHE[chave]
    p = Path(chave)
    if not p.is_file():
        return None
    try:
        surf = cairo.ImageSurface.create_from_png(str(p))
        _IMAGEM_APOIO_CACHE[chave] = surf
        return surf
    except Exception:
        return None


def _carregar_fundo_img(path: Path | str | None) -> cairo.ImageSurface | None:
    """Carrega o PNG de fundo uma vez por caminho (cache de processo)."""
    if not path:
        return None
    chave = str(path)
    if chave in _FUNDO_IMG_CACHE:
        return _FUNDO_IMG_CACHE[chave]
    p = Path(chave)
    if not p.is_file():
        return None
    try:
        surf = _acalmar_fundo(p)
    except Exception:
        surf = None
    if surf is None:
        try:
            surf = cairo.ImageSurface.create_from_png(str(p))
        except Exception:
            return None
    _FUNDO_IMG_CACHE[chave] = surf
    return surf


# "Menos é mais": o fundo gerado é só ambientação. Desfocar, dessaturar e escurecer
# faz a Pipoca, os objetos e o texto saltarem à frente (efeito de profundidade de campo).
FUNDO_DESFOQUE_PX = float(os.environ.get("PIPOCA_FUNDO_DESFOQUE", "6"))
FUNDO_SATURACAO = float(os.environ.get("PIPOCA_FUNDO_SATURACAO", "0.65"))
FUNDO_BRILHO = float(os.environ.get("PIPOCA_FUNDO_BRILHO", "0.62"))
FUNDO_CONTRASTE = 0.85


def _acalmar_fundo(path: Path) -> cairo.ImageSurface | None:
    """Abre o PNG de fundo e aplica desfoque + dessaturação + escurecimento leves.

    Feito uma vez por caminho (o resultado fica no cache), então vale também para
    fundos que já estavam gerados antes desta mudança.
    """
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

    img = Image.open(path).convert("RGB")
    if FUNDO_DESFOQUE_PX > 0:
        # Desfoque em 1/4 do tamanho: bem mais barato e o resultado é o mesmo
        w, h = img.size
        peq = img.resize((max(1, w // 4), max(1, h // 4)), Image.Resampling.BILINEAR)
        peq = peq.filter(ImageFilter.GaussianBlur(FUNDO_DESFOQUE_PX / 4.0))
        img = peq.resize((w, h), Image.Resampling.BICUBIC)
    img = ImageEnhance.Color(img).enhance(FUNDO_SATURACAO)
    img = ImageEnhance.Contrast(img).enhance(FUNDO_CONTRASTE)
    img = ImageEnhance.Brightness(img).enhance(FUNDO_BRILHO)

    # Escurece um pouco mais o palco (y 450..1150), onde ficam os objetos e a legenda
    w, h = img.size
    mascara = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mascara)
    y0, y1 = int(h * 430 / 1920), int(h * 1170 / 1920)
    md.rectangle((0, y0, w, y1), fill=70)
    mascara = mascara.filter(ImageFilter.GaussianBlur(max(1, h // 24)))
    img = Image.composite(Image.new("RGB", (w, h), (6, 8, 16)), img, mascara)

    r, g, b = img.split()
    a = Image.new("L", (w, h), 255)
    canais = (b, g, r, a) if sys.byteorder == "little" else (a, r, g, b)
    dados = bytearray(Image.merge("RGBA", canais).tobytes())
    stride = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_ARGB32, w)
    if stride != w * 4:
        return None
    return cairo.ImageSurface.create_for_data(dados, cairo.FORMAT_ARGB32, w, h, stride)


def _desenhar_fundo_img(
    ctx: cairo.Context,
    surf: cairo.ImageSurface,
    t: float,
    dur: float,
    cam_pan_x: float,
) -> None:
    """Desenha o fundo gerado com Ken Burns leve (zoom 1.00→1.06 + pan suave)."""
    iw = max(1, surf.get_width())
    ih = max(1, surf.get_height())
    progresso = clamp(t / max(0.001, dur), 0.0, 1.0)
    zoom = 1.0 + 0.06 * progresso
    # Pan acompanha a câmera, bem sutil, para não competir com a Pipoca
    pan = cam_pan_x * 0.12

    dw = WIDTH * zoom
    dh = HEIGHT * zoom
    x0 = (WIDTH - dw) * 0.5 - pan
    y0 = (HEIGHT - dh) * 0.5

    ctx.save()
    ctx.translate(x0, y0)
    sx = dw / iw
    sy = dh / ih
    ctx.scale(sx, sy)
    pat = cairo.SurfacePattern(surf)
    pat.set_filter(cairo.FILTER_BILINEAR)
    ctx.set_source(pat)
    ctx.paint()
    ctx.restore()


def _desenhar_imagem_apoio(ctx: cairo.Context, surf: cairo.ImageSurface, t: float) -> None:
    """Desenha uma imagem de apoio em moldura arredondada na faixa do palco (y 450..950)."""
    iw = max(1, surf.get_width())
    ih = max(1, surf.get_height())
    card_w, card_h = 620.0, 400.0
    cx = WIDTH * 0.48
    cy = 700.0 + math.sin(t * 2.2) * 6.0
    x0 = cx - card_w * 0.5
    y0 = cy - card_h * 0.5

    ctx.save()
    # Sombra suave
    rounded_rect(ctx, x0 + 6.0, y0 + 10.0, card_w, card_h, 28.0)
    ctx.set_source_rgba(0.0, 0.0, 0.0, 0.38)
    ctx.fill()

    # Clip arredondado para a imagem
    ctx.save()
    rounded_rect(ctx, x0, y0, card_w, card_h, 26.0)
    ctx.clip()
    scale = max(card_w / iw, card_h / ih) * (1.0 + 0.05 * min(1.0, t / 6.0))
    dw = iw * scale
    dh = ih * scale
    ctx.translate(cx - dw * 0.5, cy - dh * 0.5)
    ctx.scale(scale, scale)
    ctx.set_source_surface(surf, 0.0, 0.0)
    ctx.paint()
    ctx.restore()

    # Borda dourada da identidade da Pipoca
    rounded_rect(ctx, x0, y0, card_w, card_h, 26.0)
    ctx.set_source_rgb(*hex_to_rgb("#F5C542"))
    ctx.set_line_width(6.0)
    ctx.stroke()
    ctx.restore()


def desenhar_quadro_cena(
    ctx: cairo.Context,
    cena: Cena,
    fantasia: Fantasia,
    t: float,
    transicao_entrada: TransicaoTipo = "corte",
    duracao_entrada: float = 0.0,
    mostrar_zonas_seguras: bool = False,
    envelope_boca: list[float] | None = None,
    imagem_apoio_path: Path | str | None = None,
) -> None:
    """Desenha um quadro completo (1080x1920) de uma cena no instante t."""
    dur = cena.duracao_segundos
    zoom, fx, fy, pan_x = _calcular_camera(cena.planos, t, dur, cena.pipoca_x)

    # Limpa o quadro base para nunca vazar pixels de um quadro anterior
    ctx.set_source_rgb(0.04, 0.06, 0.12)
    ctx.rectangle(0.0, 0.0, WIDTH, HEIGHT)
    ctx.fill()

    # Garante que o viewport da câmera com zoom nunca exponha bordas fora de [0..W, 0..H]
    half_w = WIDTH / (2.0 * max(1.0, zoom))
    half_h = HEIGHT / (2.0 * max(1.0, zoom))
    cam_cx = clamp(lerp(WIDTH * 0.5, fx, 0.65), half_w, WIDTH - half_w)
    cam_cy = clamp(lerp(HEIGHT * 0.5, fy, 0.65), half_h, HEIGHT - half_h)

    # 1. Mundo com câmera (cenário em parallax, figurantes, objetos, Pipoca)
    ctx.save()
    ctx.translate(WIDTH * 0.5, HEIGHT * 0.5)
    ctx.scale(zoom, zoom)
    ctx.translate(-cam_cx, -cam_cy)

    surf_fundo = _carregar_fundo_img(cena.fundo_img)
    if surf_fundo is not None:
        # Fundo gerado por imagem no lugar do cenário procedural; partículas leves por cima.
        _desenhar_fundo_img(ctx, surf_fundo, t, dur, pan_x)
        desenhar_particulas_cenario(ctx, cena.cenario, t, w=WIDTH, h=HEIGHT, alpha_escala=0.2)
        # A imagem já cobre as camadas "fundo" e "meio"; mantém só a "frente".
    else:
        desenhar_cenario(ctx, cena.cenario, t, cam_pan_x=pan_x, w=WIDTH, h=HEIGHT)
        desenhar_elementos(ctx, cena, t, "fundo", cam_pan_x=pan_x)

    # Imagem de apoio opcional no palco
    surf_apoio = _carregar_imagem_apoio(imagem_apoio_path)
    if surf_apoio is not None:
        _desenhar_imagem_apoio(ctx, surf_apoio, t)

    if surf_fundo is None:
        desenhar_elementos(ctx, cena, t, "meio", cam_pan_x=pan_x)

    # Figurantes genéricos no palco
    for fig in cena.figurantes:
        desenhar_figurante(ctx, fig, t)

    # Objetos ilustrados no palco
    for obj in cena.objetos:
        desenhar_objeto(ctx, obj, t)

    # Mascote Pipoca (faixa 1150..1900, pés em y=1715 para ficar acima dos 180px inferiores)
    boca_real = _abertura_boca_no_instante(t, envelope_boca, cena.palavras_tempo)
    pose = calcular_pose_pipoca(
        t=t,
        duracao_cena=dur,
        base_x=cena.pipoca_x * WIDTH,
        ground_y=1715.0,
        expressao_base=cena.expressao,
        fantasia=fantasia,
        acoes=cena.acoes_pipoca,
        falando=True if boca_real is None else (boca_real > 0.05),
        abertura_boca_override=boca_real,
    )
    hand_x, hand_y = desenhar_pipoca(ctx, pose)

    # Se a Pipoca estiver segurando um objeto, desenha-o na mão direita
    if pose.held_object and pose.held_object in OBJETOS_REGISTRY:
        ctx.save()
        ctx.translate(hand_x, hand_y - 35.0)
        ctx.scale(0.62, 0.62)
        OBJETOS_REGISTRY[pose.held_object](ctx, t, None)  # type: ignore[index]
        ctx.restore()

    # Primeiro plano do cenário (cantos de baixo), por cima da Pipoca
    desenhar_elementos(ctx, cena, t, "frente", cam_pan_x=pan_x)

    ctx.restore()

    # 2. Vinheta suave em espaço de tela
    desenhar_vinheta(ctx, cena.cenario, w=WIDTH, h=HEIGHT)

    # 3. Tipografia em espaço de tela (Topo + Legenda)
    desenhar_topo(ctx, cena.titulo_topo, cena.subtitulo_topo, t, incerto=cena.incerto)
    desenhar_legenda(ctx, cena.narracao, t, dur, cena.palavras_tempo)

    # 4. Transição de entrada (vinda da cena anterior)
    if transicao_entrada != "corte" and duracao_entrada > 0.0 and t < duracao_entrada:
        aplicar_transicao(ctx, transicao_entrada, t / duracao_entrada, WIDTH, HEIGHT, entrando=True)

    # 5. Transição de saída
    t_out_ini = dur - cena.duracao_transicao
    if cena.transicao_saida != "corte" and t >= t_out_ini:
        p_out = (t - t_out_ini) / max(0.001, cena.duracao_transicao)
        aplicar_transicao(ctx, cena.transicao_saida, p_out, WIDTH, HEIGHT, entrando=False)

    # 6. Overlay opcional de zonas seguras (modo preview)
    if mostrar_zonas_seguras:
        desenhar_zonas_seguras(ctx, WIDTH, HEIGHT)


def _ffmpeg_cmd_prefix() -> list[str]:
    """Usa nice -n 19 no Linux para não travar o painel; no Windows usa priority flag."""
    if sys.platform != "win32" and shutil.which("nice"):
        return ["nice", "-n", "19", "ffmpeg"]
    return ["ffmpeg"]


def _subprocess_kwargs() -> dict[str, Any]:
    if sys.platform == "win32":
        # BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
        return {"creationflags": 0x00004000}
    return {}


def _renderizar_cena_worker(
    cena_dict: dict[str, Any],
    fantasia: Fantasia,
    transicao_entrada: TransicaoTipo,
    duracao_entrada: float,
    saida_cena_str: str,
    mostrar_zonas_seguras: bool,
    envelope_boca: list[float] | None = None,
    imagem_apoio_path: str | None = None,
) -> MetricasCena:
    """Renderiza uma única cena escrevendo quadros BGRA direto no stdin do ffmpeg."""
    # Baixa prioridade do worker em Linux
    if sys.platform != "win32":
        try:
            os.nice(19)
        except OSError:
            pass

    cena = resolver_gatilhos(Cena.model_validate(cena_dict))
    saida_final = Path(saida_cena_str)
    saida_final.parent.mkdir(parents=True, exist_ok=True)
    saida_tmp = saida_final.with_suffix(".tmp.mp4")

    total_quadros = max(1, int(round(cena.duracao_segundos * FPS)))

    cmd = _ffmpeg_cmd_prefix() + [
        "-y",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgra",
        "-s",
        f"{WIDTH}x{HEIGHT}",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "19",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(saida_tmp),
    ]

    t0 = time.perf_counter()
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, WIDTH, HEIGHT)
    ctx = cairo.Context(surface)

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        **_subprocess_kwargs(),
    )
    assert proc.stdin is not None
    assert proc.stderr is not None

    try:
        for frame_idx in range(total_quadros):
            t = frame_idx / float(FPS)
            desenhar_quadro_cena(
                ctx,
                cena=cena,
                fantasia=fantasia,
                t=t,
                transicao_entrada=transicao_entrada,
                duracao_entrada=duracao_entrada,
                mostrar_zonas_seguras=mostrar_zonas_seguras,
                envelope_boca=envelope_boca,
                imagem_apoio_path=imagem_apoio_path,
            )
            proc.stdin.write(surface_bytes(surface))
        proc.stdin.close()
    except Exception:
        proc.kill()
        proc.wait()
        if saida_tmp.exists():
            saida_tmp.unlink(missing_ok=True)
        raise

    stderr_bytes = proc.stderr.read()
    ret = proc.wait()
    if ret != 0:
        if saida_tmp.exists():
            saida_tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg falhou na cena '{cena.id}' (código {ret}): {stderr_bytes.decode('utf-8', 'ignore')}")

    # Rename atômico: só aparece o arquivo final se o render terminou 100% íntegro
    os.replace(saida_tmp, saida_final)

    elapsed = time.perf_counter() - t0
    return MetricasCena(
        cena_id=cena.id,
        quadros=total_quadros,
        tempo_s=round(elapsed, 3),
        ms_por_quadro=round((elapsed / total_quadros) * 1000.0, 2),
        pico_ram_mb=_pico_ram_mb(),
    )


def concatenar_cenas_com_audio(
    arquivos_cenas: list[Path],
    saida_final: Path,
    audio_path: Path | None = None,
) -> None:
    """Concatena as cenas com -c:v copy e adiciona faixa AAC (áudio real ou silêncio limpo)."""
    saida_final.parent.mkdir(parents=True, exist_ok=True)
    saida_tmp = saida_final.with_suffix(".tmp.mp4")

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".txt", encoding="utf-8", delete=False, dir=str(saida_final.parent)
    ) as f:
        lista_path = Path(f.name)
        for p in arquivos_cenas:
            escaped = p.resolve().as_posix().replace("'", "'\\''")
            f.write(f"file '{escaped}'\n")

    try:
        cmd = _ffmpeg_cmd_prefix() + [
            "-y",
            "-loglevel",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(lista_path),
        ]
        if audio_path is not None and audio_path.is_file():
            cmd += ["-i", str(audio_path), "-map", "0:v:0", "-map", "1:a:0"]
        else:
            # Faixa AAC silenciosa padrão (44.1 kHz estéreo) para compatibilidade total H.264 + AAC
            cmd += [
                "-f",
                "lavfi",
                "-i",
                "anullsrc=channel_layout=stereo:sample_rate=44100",
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
            ]
        cmd += [
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(saida_tmp),
        ]
        res = subprocess.run(cmd, capture_output=True, **_subprocess_kwargs())
        if res.returncode != 0:
            raise RuntimeError(
                f"ffmpeg concat falhou (código {res.returncode}): {res.stderr.decode('utf-8', 'ignore')}"
            )
        os.replace(saida_tmp, saida_final)
    finally:
        lista_path.unlink(missing_ok=True)
        if saida_tmp.exists():
            saida_tmp.unlink(missing_ok=True)


_concatenar_cenas_com_audio = concatenar_cenas_com_audio


def renderizar_cena_unica(
    roteiro: Roteiro,
    cena_idx: int,
    saida_cena_mp4: str | Path,
    envelope_boca: list[float] | None = None,
    mostrar_zonas_seguras: bool = False,
    imagem_apoio_path: str | Path | None = None,
) -> MetricasCena:
    """Renderiza apenas uma cena do roteiro (usado para refazer só uma cena sem re-renderizar o resto)."""
    if cena_idx < 0 or cena_idx >= len(roteiro.cenas):
        raise IndexError(f"Índice de cena inválido: {cena_idx}")
    cena = roteiro.cenas[cena_idx]
    if cena_idx > 0:
        prev = roteiro.cenas[cena_idx - 1]
        t_ent: TransicaoTipo = prev.transicao_saida
        d_ent = prev.duracao_transicao * 0.55 if t_ent != "corte" else 0.0
    else:
        t_ent = "corte"
        d_ent = 0.0
    return _renderizar_cena_worker(
        cena.model_dump(),
        roteiro.fantasia_da_cena(cena),
        t_ent,
        d_ent,
        str(Path(saida_cena_mp4).resolve()),
        mostrar_zonas_seguras,
        envelope_boca,
        str(imagem_apoio_path) if imagem_apoio_path else None,
    )


def renderizar_previews(
    roteiro: Roteiro,
    output_dir: str | Path,
    incluir_zonas_seguras: bool = True,
) -> list[Path]:
    """Gera quadros PNG de pré-visualização (um por cena + um com zonas seguras)."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, WIDTH, HEIGHT)
    ctx = cairo.Context(surface)
    gerados: list[Path] = []

    for idx, cena in enumerate(roteiro.cenas):
        cena = resolver_gatilhos(cena)
        t_sample = cena.duracao_segundos * 0.45
        desenhar_quadro_cena(
            ctx,
            cena=cena,
            fantasia=roteiro.fantasia_da_cena(cena),
            t=t_sample,
            mostrar_zonas_seguras=False,
        )
        png_path = out / f"preview_{idx + 1:02d}_{cena.id}.png"
        surface.write_to_png(str(png_path))
        gerados.append(png_path)

    if incluir_zonas_seguras and roteiro.cenas:
        cena0 = roteiro.cenas[0]
        desenhar_quadro_cena(
            ctx,
            cena=cena0,
            fantasia=roteiro.fantasia_da_cena(cena0),
            t=cena0.duracao_segundos * 0.50,
            mostrar_zonas_seguras=True,
        )
        safe_path = out / "preview_zonas_seguras.png"
        surface.write_to_png(str(safe_path))
        gerados.append(safe_path)

    return gerados


def renderizar_roteiro(
    roteiro: Roteiro,
    saida_mp4: str | Path,
    paralelo: int = 1,
    mostrar_zonas_seguras: bool = False,
    audio_path: str | Path | None = None,
    tmp_dir: str | Path | None = None,
    envelopes_por_cena: dict[str, list[float]] | None = None,
    cenas_dir: str | Path | None = None,
    imagens_apoio: dict[str, str] | None = None,
) -> MetricasRender:
    """Renderiza um Roteiro completo em MP4 (1080x1920, 30 fps, H.264, AAC) com métricas reais."""
    saida_final = Path(saida_mp4).resolve()
    saida_final.parent.mkdir(parents=True, exist_ok=True)

    t_global = time.perf_counter()
    workers = max(1, min(paralelo, len(roteiro.cenas)))

    if cenas_dir is not None:
        owned_tmp = False
        work_dir = Path(cenas_dir)
    else:
        owned_tmp = tmp_dir is None
        work_dir = Path(tempfile.mkdtemp(prefix="pipoca_render_")) if owned_tmp else Path(tmp_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    envelopes = envelopes_por_cena or {}
    apoios = imagens_apoio or {}
    tarefas: list[tuple[int, dict[str, Any], Fantasia, TransicaoTipo, float, str, list[float] | None, str | None]] = []
    for idx, cena in enumerate(roteiro.cenas):
        if idx > 0:
            prev = roteiro.cenas[idx - 1]
            t_ent: TransicaoTipo = prev.transicao_saida
            d_ent = prev.duracao_transicao * 0.55 if t_ent != "corte" else 0.0
        else:
            t_ent = "corte"
            d_ent = 0.0
        cena_mp4 = work_dir / f"cena_{idx:02d}_{cena.id}.mp4"
        tarefas.append(
            (
                idx,
                cena.model_dump(),
                roteiro.fantasia_da_cena(cena),
                t_ent,
                d_ent,
                str(cena_mp4),
                envelopes.get(cena.id),
                apoios.get(cena.id),
            )
        )

    metricas_por_idx: dict[int, MetricasCena] = {}
    try:
        if workers == 1:
            for idx, c_dict, fant, t_ent, d_ent, c_out, env_boca, apoio in tarefas:
                metricas_por_idx[idx] = _renderizar_cena_worker(
                    c_dict, fant, t_ent, d_ent, c_out, mostrar_zonas_seguras, env_boca, apoio
                )
        else:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                fut_map = {
                    pool.submit(
                        _renderizar_cena_worker,
                        c_dict,
                        fant,
                        t_ent,
                        d_ent,
                        c_out,
                        mostrar_zonas_seguras,
                        env_boca,
                        apoio,
                    ): idx
                    for idx, c_dict, fant, t_ent, d_ent, c_out, env_boca, apoio in tarefas
                }
                for fut in as_completed(fut_map):
                    idx = fut_map[fut]
                    metricas_por_idx[idx] = fut.result()

        arquivos_ordenados = [Path(t[5]) for t in tarefas]
        concatenar_cenas_com_audio(
            arquivos_ordenados,
            saida_final,
            audio_path=Path(audio_path) if audio_path else None,
        )
    finally:
        if owned_tmp:
            shutil.rmtree(work_dir, ignore_errors=True)

    tempo_total = time.perf_counter() - t_global
    cenas_metricas = [metricas_por_idx[i] for i in range(len(tarefas))]
    total_quadros = sum(m.quadros for m in cenas_metricas)
    pico_ram = max([_pico_ram_mb()] + [m.pico_ram_mb for m in cenas_metricas])

    return MetricasRender(
        backend_cairo=CAIRO_BACKEND,
        largura=WIDTH,
        altura=HEIGHT,
        fps=FPS,
        paralelo=workers,
        total_quadros=total_quadros,
        duracao_video_s=round(total_quadros / float(FPS), 3),
        tempo_total_s=round(tempo_total, 3),
        ms_por_quadro=round((tempo_total / max(1, total_quadros)) * 1000.0, 2),
        fps_render=round(total_quadros / max(0.001, tempo_total), 2),
        pico_ram_mb=round(pico_ram, 2),
        tamanho_bytes=saida_final.stat().st_size,
        cenas=cenas_metricas,
    )
