#!/usr/bin/env python3
"""Análises complementares da avaliação v2 (revisão de 11/11/2026), calculadas sobre as previsões já salvas.

Não gera previsões: lê resultados/v2 (e, se existir, resultados/v2_origem12h) e grava em resultados/v2:
  analise_complementar.json          todos os números abaixo, usados no artigo
  comparacoes_pareadas.csv           Chronos-2 − cada um dos outros 9 métodos da Tabela 1: diferença de MAE com IC 95%
                                     (bootstrap em séries e origens), Wilcoxon por série e Diebold–Mariano por origem,
                                     com ajuste de Holm nas 9 comparações; o mesmo nas horas com lentidão > 0
                                     (família própria de 9 comparações)
  cobertura_detalhada.csv            cobertura e largura dos intervalos, separadas em horas com e sem lentidão
  erro_por_passo.csv                 MAE por passo do horizonte (1 a 24 h; com origens à 0h, passo = hora + 1)
  contribuicao_corredores.csv        redução do MAE do Chronos-2 sobre o ingênuo semanal em cada série e fração do total
  fig_erro_por_hora_e_horizonte.png  figura do artigo (erro por hora do dia com origens à 0h e às 12h)

O bootstrap usa a mesma semente e a mesma sequência de reamostragens de avaliacao_v2.py, de modo que os intervalos de 95%
coincidem com os de resultado_v2.json.

Uso (a partir de pipeline_mobilidade/): python experimento/analise_complementar.py
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import avaliacao_v2 as av  # noqa: E402

ALVO = "Chronos-2"
OUTROS = ["Chronos-2 + covariáveis", "Chronos-2 + clima observado", "LightGBM", "AutoETS", "Mediana hora-semana",
          "Sazonal semanal", "Sazonal diário", "Ingênuo", "Zero"]
PONTUAIS = ("LightGBM", "Sazonal semanal", "Sazonal diário", "Ingênuo", "Zero")   # sem intervalo de previsão
MARGENS_EQUIVALENCIA = (0.05, 0.10)
B, SEMENTE = 2000, 42


# ------------------------------------------------------------------------------------------------ estatística
def reamostragens(ns: int, nj: int, b: int = B, semente: int = SEMENTE):
    """Índices de séries e de origens de cada reamostragem, na mesma ordem de avaliacao_v2.bootstrap_dois_niveis."""
    rng = np.random.default_rng(semente)
    for _ in range(b):
        yield rng.integers(0, ns, ns), rng.integers(0, nj, nj)


def bootstrap_medias(d: np.ndarray, b: int = B, semente: int = SEMENTE) -> np.ndarray:
    """Média de cada reamostragem em dois níveis (séries × origens) da matriz de diferenças d."""
    return np.array([np.nanmean(d[np.ix_(si, ji)]) for si, ji in reamostragens(*d.shape, b, semente)])


def bootstrap_razao(num: np.ndarray, den: np.ndarray, b: int = B, semente: int = SEMENTE) -> np.ndarray:
    """Razão Σnum/Σden de cada reamostragem em dois níveis (erro médio por hora com lentidão)."""
    return np.array([num[np.ix_(si, ji)].sum() / den[np.ix_(si, ji)].sum()
                     for si, ji in reamostragens(*num.shape, b, semente)])


def tost_bootstrap(reps: np.ndarray, margem: float) -> float:
    """Valor p do TOST pela distribuição bootstrap: maior das proporções de réplicas além de −margem e de +margem."""
    return float(max(np.mean(reps <= -margem), np.mean(reps >= margem)))


def testes(dif_serie: np.ndarray, dif_origem: np.ndarray) -> dict:
    """Wilcoxon pareado (por série) e Diebold–Mariano com correção de Harvey et al. (por origem)."""
    dif_origem = dif_origem[~np.isnan(dif_origem)]
    w = stats.wilcoxon(dif_serie, zero_method="pratt")
    dm, pdm = av.diebold_mariano(dif_origem)
    return {"wilcoxon_W": float(w.statistic), "wilcoxon_p": float(w.pvalue), "DM": dm, "DM_p": pdm,
            "n_origens_DM": int(len(dif_origem)), "series_alvo_melhor": int((dif_serie < 0).sum()),
            "series_ref_melhor": int((dif_serie > 0).sum()), "empates": int((dif_serie == 0).sum())}


def _holm(res: dict, chave: str) -> None:
    for k, v in av.holm({k: r[chave] for k, r in res.items()}).items():
        res[k][f"{chave}_holm"] = v


# ------------------------------------------------------------------------------------------------ análises
def comparacoes_pareadas(jan: pd.DataFrame) -> tuple[dict, dict]:
    """Chronos-2 − cada método, em todas as horas e nas horas com lentidão > 0 (Holm em cada família de 9)."""
    mat = jan.pivot_table(index=["series_id", "origem"], columns="modelo", values="MAE")
    pos = jan.pivot_table(index=["series_id", "origem"], columns="modelo", values="soma_erro_pos")
    npos = jan[jan.modelo == ALVO].set_index(["series_id", "origem"])["n_pos"]
    todas, so_pos, reps_lgbm = {}, {}, None
    for ref in OUTROS:
        d = (mat[ALVO] - mat[ref]).unstack("origem")
        dm = d.to_numpy()
        N = npos.unstack("origem").reindex(index=d.index, columns=d.columns).to_numpy(float)
        reps = bootstrap_medias(dm)
        mae_ref = float(mat[ref].groupby("series_id").mean().mean())
        todas[ref] = {"comparacao": f"{ALVO} − {ref}", "MAE_alvo": float(mat[ALVO].groupby("series_id").mean().mean()),
                      "MAE_ref": mae_ref, "dif_MAE": float(np.nanmean(dm)),
                      "IC95": [float(np.percentile(reps, 2.5)), float(np.percentile(reps, 97.5))],
                      "dif_rel": float(np.nanmean(dm) / mae_ref),
                      **testes(np.nanmean(dm, axis=1), np.nanmean(dm, axis=0))}
        if ref == "LightGBM":
            reps_lgbm = reps
        D = (pos[ALVO] - pos[ref]).unstack("origem").reindex(index=d.index, columns=d.columns).to_numpy()
        rr = bootstrap_razao(D, N)
        den_o = N.sum(axis=0)
        so_pos[ref] = {"comparacao": f"{ALVO} − {ref}", "dif_MAE": float(D.sum() / N.sum()),
                       "MAE_alvo": float(pos[ALVO].sum() / npos.sum()), "MAE_ref": float(pos[ref].sum() / npos.sum()),
                       "IC95": [float(np.percentile(rr, 2.5)), float(np.percentile(rr, 97.5))],
                       **testes(D.sum(axis=1) / N.sum(axis=1), np.where(den_o > 0, D.sum(axis=0) / np.where(den_o > 0, den_o, 1), np.nan))}
    for res in (todas, so_pos):
        _holm(res, "wilcoxon_p")
        _holm(res, "DM_p")
    # equivalência com o LightGBM: intervalo relativo e TOST exploratório (margens definidas após os resultados)
    t = todas["LightGBM"]
    ic90 = [float(np.percentile(reps_lgbm, 5)), float(np.percentile(reps_lgbm, 95))]
    equiv = {"MAE_LightGBM": t["MAE_ref"], "dif_MAE": t["dif_MAE"], "IC95": t["IC95"], "IC90": ic90,
             "IC95_rel": [v / t["MAE_ref"] for v in t["IC95"]], "IC90_rel": [v / t["MAE_ref"] for v in ic90],
             "margem_minima_rel_5pct": max(abs(v) for v in ic90) / t["MAE_ref"],
             "TOST": {f"{m:.0%}": {"margem_km": m * t["MAE_ref"], "p": tost_bootstrap(reps_lgbm, m * t["MAE_ref"]),
                                   "IC90_dentro": bool(-m * t["MAE_ref"] < ic90[0] and ic90[1] < m * t["MAE_ref"])}
                      for m in MARGENS_EQUIVALENCIA},
             "observacao": "margens escolhidas depois de conhecidos os resultados: análise exploratória"}
    return {"todas_as_horas": todas, "horas_com_lentidao": so_pos, "equivalencia_LightGBM": equiv}, reps_lgbm


def decomposicao_horas(jan: pd.DataFrame) -> dict:
    j = jan.assign(erro_zero=jan.MAE * jan.n - jan.soma_erro_pos, n_zero=jan.n - jan.n_pos)
    g = j.groupby("modelo")[["erro_zero", "n_zero", "soma_erro_pos", "n_pos", "n", "soma_y"]].sum()
    return {m: {"frac_horas_com_lentidao": float(r.n_pos / r.n), "MAE_horas_sem_lentidao": float(r.erro_zero / r.n_zero),
                "MAE_horas_com_lentidao": float(r.soma_erro_pos / r.n_pos),
                "lentidao_media_nas_horas_com_lentidao": float(r.soma_y / r.n_pos),
                # previsão pontual vista como distribuição degenerada: WQL = Σ|y − ŷ| / Σy (a previsão zero vale 1)
                "WQL_degenerado": float((r.erro_zero + r.soma_erro_pos) / r.soma_y)}
            for m, r in g.iterrows()}


def cobertura_detalhada(prev: pd.DataFrame) -> pd.DataFrame:
    linhas = []
    for m, g in prev[prev[av.QCOLS[0]].notna()].groupby("modelo"):
        if m in PONTUAIS:
            continue
        pos = g.y > 0
        c80 = (g.y >= g["q0.1"]) & (g.y <= g["q0.9"])
        c90 = (g.y >= g["q0.05"]) & (g.y <= g["q0.95"])
        w80, w90 = g["q0.9"] - g["q0.1"], g["q0.95"] - g["q0.05"]
        linhas.append({"modelo": m, "cob80": c80.mean(), "cob90": c90.mean(),
                       "cob80_sem_lentidao": c80[~pos].mean(), "cob80_com_lentidao": c80[pos].mean(),
                       "cob90_sem_lentidao": c90[~pos].mean(), "cob90_com_lentidao": c90[pos].mean(),
                       "frac_limite_inferior_80_acima_de_zero_sem_lentidao": (g.loc[~pos, "q0.1"] > 0).mean(),
                       "frac_acima_q90_com_lentidao": (g.y > g["q0.9"])[pos].mean(),
                       "frac_abaixo_q10_com_lentidao": (g.y < g["q0.1"])[pos].mean(),
                       "largura80_media": w80.mean(), "largura80_com_lentidao": w80[pos].mean(),
                       "largura90_media": w90.mean()})
    return pd.DataFrame(linhas).set_index("modelo")


def erro_por_passo(prev: pd.DataFrame) -> pd.DataFrame:
    e = prev.assign(erro=(prev.y - prev.yhat).abs())
    return e.groupby(["passo", "modelo"]).erro.mean().unstack("modelo")


def contribuicao_corredores(tab: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    t = tab.copy()
    t["reducao_km"] = t["MAE_semanal"] - t["MAE_Chronos2"]
    total = t["reducao_km"].sum()
    t["contribuicao_pct"] = 100 * t["reducao_km"] / total
    t = t.sort_values("reducao_km", ascending=False)
    t["contribuicao_acumulada_pct"] = t["contribuicao_pct"].cumsum()
    t["posicao"] = range(1, len(t) + 1)
    resumo = {"reducao_total_km": float(total), "fracao_top5": float(t.reducao_km.head(5).sum() / total),
              "fracao_top10": float(t.reducao_km.head(10).sum() / total),
              "series_com_reducao_negativa": int((t.reducao_km < 0).sum()),
              "spearman_reducao_vs_extensao_max": float(stats.spearmanr(t.reducao_km, t.extensao_max_km).statistic),
              "spearman_p": float(stats.spearmanr(t.reducao_km, t.extensao_max_km).pvalue)}
    return t, resumo


def horizonte(v2: Path, v12: Path, ids: list[str]) -> dict | None:
    """Mesmas horas (12h–23h) dos mesmos dias previstas a 1–12 h (origem 12h) e a 13–24 h (origem 0h)."""
    if not (v12 / "previsoes_chronos.parquet").exists():
        return None
    cols = ["modelo", "series_id", "origem", "passo", "timestamp", "y", "yhat"]
    modelos = None
    p12 = pd.concat([pd.read_parquet(a, columns=cols) for a in sorted(v12.glob("previsoes_*.parquet"))])
    p12 = p12[p12.series_id.isin(ids)]
    modelos = sorted(p12.modelo.unique())
    p0 = pd.concat([pd.read_parquet(a, columns=cols) for a in sorted(v2.glob("previsoes_*.parquet"))])
    p0 = p0[p0.series_id.isin(ids) & p0.modelo.isin(modelos)]
    out = {"modelos": modelos, "por_modelo": {}}
    tarde = []
    for rot, p in (("0h", p0), ("12h", p12)):
        q = p.assign(erro=(p.y - p.yhat).abs(), hora=p.timestamp.dt.hour, dia=p.timestamp.dt.normalize())
        tarde.append(q[q.hora >= 12].assign(origem_hora=rot))
    t = pd.concat(tarde)
    for m in modelos:
        g = t[t.modelo == m].pivot_table(index=["series_id", "dia"], columns="origem_hora", values="erro", aggfunc="mean")
        g = g.dropna()
        d = (g["12h"] - g["0h"]).unstack("dia").to_numpy()
        reps = bootstrap_medias(d)
        out["por_modelo"][m] = {"MAE_12h_23h_previsto_a_13_24h": float(g["0h"].mean()),
                                "MAE_12h_23h_previsto_a_1_12h": float(g["12h"].mean()),
                                "dif": float(np.nanmean(d)), "IC95": [float(np.percentile(reps, 2.5)),
                                                                       float(np.percentile(reps, 97.5))],
                                "reducao_rel": float(1 - g["12h"].mean() / g["0h"].mean())}
    e12 = p12.assign(erro=(p12.y - p12.yhat).abs(), hora=p12.timestamp.dt.hour)
    out["MAE_por_hora_origem_12h"] = e12.groupby(["hora", "modelo"]).erro.mean().unstack("modelo")
    return out


def figura(passo0: pd.DataFrame, hz: dict | None, destino: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.ticker
    tinta, grade = "#52514e", "#e4e3df"
    # três primeiras cores da paleta categórica de referência (validadas para daltonismo em todos os pares)
    estilos = {ALVO: ("#257de0", "o"), "LightGBM": ("#f47230", "s"), "Sazonal semanal": ("#00b894", "D")}
    nomes = {ALVO: "Chronos-2", "LightGBM": "LightGBM", "Sazonal semanal": "Ingênuo semanal"}
    fig, ax = plt.subplots(figsize=(7, 3.6))
    horas = np.arange(24)
    for m, (cor, mk) in estilos.items():
        ax.plot(horas, passo0.loc[horas + 1, m].to_numpy(), color=cor, lw=1.6, marker=mk, ms=3.5,
                label=f"{nomes[m]} – origem 0h")
        # origem às 12h: só para os métodos que dependem da origem (o ingênuo semanal é igual nas duas) e só das 12h às
        # 23h, as horas das mesmas datas (das 0h às 11h, a origem às 12h prevê o dia seguinte, que não é pareado)
        if hz is not None and m != "Sazonal semanal" and m in hz["MAE_por_hora_origem_12h"]:
            h12 = np.arange(12, 24)
            ax.plot(h12, hz["MAE_por_hora_origem_12h"].loc[h12, m].to_numpy(), color=cor, lw=1.3, ls="--",
                    marker=mk, ms=3.5, mfc="white", label=f"{nomes[m]} – origem 12h")
    if hz is not None:
        ax.axvline(12, color=tinta, lw=0.6)
        ax.text(12.2, ax.get_ylim()[1] * 0.97, "origem 12h", fontsize=7, color=tinta, va="top")
    ax.set_xticks(range(0, 24, 2))
    ax.set_xticklabels([f"{h}h" for h in range(0, 24, 2)])
    ax.set_xlabel("Hora do dia", fontsize=9)
    ax.set_ylabel("MAE (km)")
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:.1f}".replace(".", ",")))
    ax.legend(frameon=False, fontsize=7, ncol=1, loc="upper left")
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    ax.grid(axis="y", color=grade, lw=0.6)
    ax.tick_params(colors=tinta)
    fig.tight_layout()
    fig.savefig(destino, dpi=300)
    plt.close(fig)


# ------------------------------------------------------------------------------------------------ principal
def _carregar_janelas(v2: Path, ids: list[str]) -> pd.DataFrame:
    jan = pd.read_csv(v2 / "metricas_por_janela.csv", parse_dates=["origem"])
    return jan[jan.series_id.isin(ids) & jan.modelo.isin([ALVO, *OUTROS])]


def _carregar_previsoes(v2: Path, ids: list[str]) -> pd.DataFrame:
    partes = []
    for a in sorted(v2.glob("previsoes_*.parquet")):
        p = pd.read_parquet(a)
        partes.append(p[p.series_id.isin(ids) & p.modelo.isin([ALVO, *OUTROS])])
    return pd.concat(partes, ignore_index=True)


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    ap.add_argument("--saida", default=str(RAIZ / "resultados" / "v2"))
    ap.add_argument("--origem12h", default=str(RAIZ / "resultados" / "v2_origem12h"))
    a = ap.parse_args(argv)
    v2, v12 = Path(a.saida), Path(a.origem12h)
    meta = pd.read_csv(v2 / "metadados_series.csv")
    ids = meta.loc[meta.frac_dias_uteis_2022 >= av.LIMIAR_PRINCIPAL, "series_id"].tolist()
    jan = _carregar_janelas(v2, ids)
    prev = _carregar_previsoes(v2, ids)

    comp, _ = comparacoes_pareadas(jan)
    cob = cobertura_detalhada(prev)
    passo = erro_por_passo(prev)
    contrib, resumo_contrib = contribuicao_corredores(pd.read_csv(v2 / "tabela_corredores.csv", index_col=0))
    hz = horizonte(v2, v12, ids)
    figura(passo, hz, v2 / "fig_erro_por_hora_e_horizonte.png")

    linhas = []
    for familia, res in (("todas as horas", comp["todas_as_horas"]), ("horas com lentidão > 0", comp["horas_com_lentidao"])):
        for ref, r in res.items():
            linhas.append({"familia": familia, "metodo": ref, **{k: v for k, v in r.items() if k != "IC95"},
                           "IC95_inf": r["IC95"][0], "IC95_sup": r["IC95"][1]})
    pd.DataFrame(linhas).to_csv(v2 / "comparacoes_pareadas.csv", index=False)
    cob.to_csv(v2 / "cobertura_detalhada.csv")
    passo.to_csv(v2 / "erro_por_passo.csv")
    contrib.to_csv(v2 / "contribuicao_corredores.csv")

    res = {"executado_em": datetime.now().isoformat(timespec="seconds"), "n_series": len(ids),
           "n_origens": int(jan.origem.nunique()), "bootstrap": {"reamostragens": B, "semente": SEMENTE},
           **comp, "decomposicao_horas": decomposicao_horas(jan),
           "cobertura": cob.to_dict(orient="index"),
           "erro_por_passo": {m: {int(k): float(v) for k, v in passo[m].items()} for m in passo.columns},
           "contribuicao_corredores": resumo_contrib,
           "wql": {"definicao": "WQL = 2 Σ_t Σ_q ρ_q(y_t, ŷ_t^q) / (11 Σ_t y_t), com 11 quantis de 0,05 a 0,95",
                   "previsao_zero": "quantis todos iguais a zero: ρ_q = q·y e Σ_q q = 5,5, logo WQL = 1 por construção"}}
    if hz is not None:
        res["horizonte_origem_12h"] = {k: v for k, v in hz.items() if k != "MAE_por_hora_origem_12h"}
    (v2 / "analise_complementar.json").write_text(json.dumps(res, indent=2, ensure_ascii=False, default=float),
                                                  encoding="utf-8")
    t = pd.DataFrame(comp["todas_as_horas"]).T[["dif_MAE", "IC95", "wilcoxon_p_holm", "DM_p_holm", "series_alvo_melhor"]]
    print(t.to_string())
    return res


if __name__ == "__main__":
    main()
