#!/usr/bin/env python3
"""Avaliação complementar do horizonte: as mesmas 46 datas de origem da avaliação v2, às 12h em vez de 0h.

Na avaliação principal, todas as origens são à 0h; por isso o passo h do horizonte coincide com a hora h − 1 do dia, e o
erro por passo mistura o efeito da antecedência com o ciclo diário da lentidão. Repetindo as previsões com origem às
12h, cada hora do dia passa a ser prevista com outra antecedência (por exemplo, 17h: passo 18 com origem à 0h e passo 6
com origem às 12h), o que separa os dois efeitos.

Roda, com o mesmo código de previsão de avaliacao_v2.py, as linhas de base, o AutoETS, o LightGBM global (treinado no
mesmo painel de 74 séries da avaliação principal) e o Chronos-2 univariado, e grava as previsões das 43 séries do
conjunto principal em resultados/v2_origem12h/. O Chronos-2 prevê cada série de forma independente do lote, de modo que
rodá-lo só nas 43 séries não altera as previsões.

Uso (a partir de pipeline_mobilidade/; rode as famílias uma de cada vez, como na avaliação principal):
  python experimento/horizonte_origem12h.py rodar --modelos baselines
  python experimento/horizonte_origem12h.py rodar --modelos ets
  python experimento/horizonte_origem12h.py rodar --modelos lgbm
  python experimento/horizonte_origem12h.py rodar --modelos chronos        # ~20 min em CPU
  python experimento/horizonte_origem12h.py avaliar                        # erro por hora do dia e por passo
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import avaliacao_v2 as av  # noqa: E402

HORA_ORIGEM = 12
FAMILIAS = ("baselines", "ets", "lgbm", "chronos")


def origens_12h() -> list[pd.Timestamp]:
    return av.origens_teste(inicio=av.INICIO_TESTE + pd.Timedelta(hours=HORA_ORIGEM))


def rodar(entrada: Path, saida: Path, familias: list[str], device: str) -> None:
    meta, larga = av._carregar(entrada, av.LIMIAR_PRINCIPAL)          # 43 séries
    _, larga_painel = av._carregar(entrada, min(av.LIMIARES))          # 74 séries: painel de treino do LightGBM
    origens = origens_12h()
    print(f"{larga.shape[1]} séries; {len(origens)} origens ({origens[0]} a {origens[-1]})", flush=True)
    for fam in familias:
        t0 = time.time()
        if fam == "baselines":
            df = av.rodar_baselines(larga, origens)
        elif fam == "ets":
            df = av.rodar_ets(larga, origens)
        elif fam == "lgbm":
            df = av.rodar_lgbm(larga_painel, origens)
            df = df[df.series_id.isin(larga.columns)]
        elif fam == "chronos":
            df = av.rodar_chronos(larga, origens, "univariado", meta, device, saida / "parciais")
        else:
            raise SystemExit(f"família desconhecida: {fam}")
        df.to_parquet(saida / f"previsoes_{fam}.parquet", index=False)
        print(f"[{fam}] {len(df):,} linhas em {time.time() - t0:.0f} s", flush=True)


def _erros(pasta: Path, ids) -> pd.DataFrame:
    partes = []
    for a in sorted(pasta.glob("previsoes_*.parquet")):
        p = pd.read_parquet(a, columns=["modelo", "series_id", "origem", "passo", "timestamp", "y", "yhat"])
        partes.append(p[p.series_id.isin(ids)])
    p = pd.concat(partes, ignore_index=True)
    p["erro"] = (p.y - p.yhat).abs()
    p["hora"] = p.timestamp.dt.hour
    return p


def avaliar(entrada: Path, saida: Path) -> dict:
    """Erro por hora do dia e por passo nas duas horas de origem (0h: avaliação principal; 12h: esta avaliação)."""
    meta = pd.read_csv(entrada / "metadados_series.csv")
    ids = meta.loc[meta.frac_dias_uteis_2022 >= av.LIMIAR_PRINCIPAL, "series_id"].tolist()
    e12 = _erros(saida, ids)
    modelos = sorted(e12.modelo.unique())
    e0 = _erros(entrada, ids)
    e0 = e0[e0.modelo.isin(modelos)]
    linhas = []
    for rot, e in (("0h", e0), ("12h", e12)):
        g = e.groupby(["modelo", "hora"]).agg(MAE=("erro", "mean"), passo=("passo", "first")).reset_index()
        linhas.append(g.assign(origem=rot))
    tab = pd.concat(linhas, ignore_index=True)
    tab.to_csv(saida / "erro_por_hora_e_origem.csv", index=False)
    larga = tab.pivot_table(index=["modelo", "hora"], columns="origem", values=["MAE", "passo"])
    larga.columns = [f"{a}_{b}" for a, b in larga.columns]
    larga = larga.reset_index()
    # horas em que a origem às 12h está mais perto (passos 1 a 12 com origem às 12h = 12h a 23h)
    perto = larga[larga.hora >= HORA_ORIGEM]
    res = {"executado_em": datetime.now().isoformat(timespec="seconds"), "hora_origem": HORA_ORIGEM,
           "n_series": len(ids), "origens": [str(o) for o in origens_12h()], "modelos": modelos, "por_modelo": {}}
    for m, g in larga.groupby("modelo"):
        gp = perto[perto.modelo == m]
        res["por_modelo"][m] = {
            "MAE_medio_origem_0h": float(e0.loc[e0.modelo == m, "erro"].mean()),
            "MAE_medio_origem_12h": float(e12.loc[e12.modelo == m, "erro"].mean()),
            "MAE_passo_origem_12h": {int(k): float(v) for k, v in e12[e12.modelo == m].groupby("passo").erro.mean().items()},
            # 12h–23h: previstas a 1–12 h (origem 12h) e a 13–24 h (origem 0h)
            "MAE_12h_23h_perto": float(np.average(gp["MAE_12h"])),
            "MAE_12h_23h_longe": float(np.average(gp["MAE_0h"])),
            "reducao_rel_12h_23h": float(1 - gp["MAE_12h"].mean() / gp["MAE_0h"].mean()),
            "MAE_por_hora": {int(r.hora): {"origem_0h": float(r.MAE_0h), "passo_0h": int(r.passo_0h),
                                           "origem_12h": float(r.MAE_12h), "passo_12h": int(r.passo_12h)}
                             for r in g.itertuples()},
        }
    (saida / "horizonte.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(pd.DataFrame({m: {k: v for k, v in d.items() if not isinstance(v, dict)} for m, d in res["por_modelo"].items()})
          .T.round(4).to_string())
    return res


def main(argv=None) -> None:
    p = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    p.add_argument("etapa", choices=["rodar", "avaliar"])
    p.add_argument("--entrada", default=str(RAIZ / "resultados" / "v2"), help="pasta da avaliação principal (origens à 0h)")
    p.add_argument("--saida", default=str(RAIZ / "resultados" / "v2_origem12h"))
    p.add_argument("--modelos", nargs="+", default=list(FAMILIAS), choices=FAMILIAS)
    p.add_argument("--device", default="cpu")
    a = p.parse_args(argv)
    entrada, saida = Path(a.entrada), Path(a.saida)
    saida.mkdir(parents=True, exist_ok=True)
    if a.etapa == "rodar":
        rodar(entrada, saida, a.modelos, a.device)
    else:
        avaliar(entrada, saida)


if __name__ == "__main__":
    main()
