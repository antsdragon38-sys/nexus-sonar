from __future__ import annotations

import argparse
import math
import sys
from typing import List

from backtest_labo import run_backtest, run_labo
from config import DUREE_MAX_BOUGIES, SYMBOLES_DEFAUT


def _normaliser_symboles(symboles: List[str]) -> List[str]:
    propres: List[str] = []
    vus: set[str] = set()
    for s in symboles:
        sym = str(s).strip().upper()
        if sym and sym not in vus:
            vus.add(sym)
            propres.append(sym)
    return propres


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Nexus Sonar unifié (modulaire)")
    parser.add_argument(
        "--mode",
        choices=["live", "backtest", "labo", "test", "explorer"],
        default="live",
    )
    parser.add_argument("--jours", type=int, default=90)
    parser.add_argument("--symboles", nargs="+", default=list(SYMBOLES_DEFAUT))
    parser.add_argument("--frais", type=float, default=0.10, help="frais par ordre, en %%")
    parser.add_argument("--glissement", type=float, default=0.05, help="glissement, en %%")
    parser.add_argument(
        "--duree",
        type=int,
        default=DUREE_MAX_BOUGIES,
        help="durée max d'un trade, en bougies",
    )
    parser.add_argument(
        "--une-fois",
        action="store_true",
        help="mode live : un seul scan puis arrêt",
    )
    return parser


def main(argv: List[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.jours <= 0 or args.jours > 3650:
        parser.error("--jours doit être compris entre 1 et 3650.")
    if args.duree <= 0 or args.duree > 10000:
        parser.error("--duree doit être compris entre 1 et 10000.")
    if not (math.isfinite(args.frais) and math.isfinite(args.glissement)):
        parser.error("--frais et --glissement doivent être des nombres finis.")
    if args.frais < 0.0 or args.glissement < 0.0:
        parser.error("--frais et --glissement doivent être positifs ou nuls.")

    symboles = _normaliser_symboles(list(args.symboles))
    if not symboles and args.mode in ("backtest", "labo", "explorer"):
        parser.error("Aucun symbole valide fourni.")

    if args.mode == "test":
        from selftest import lancer_test

        lancer_test()
    elif args.mode == "explorer":
        from explorateur import explorer

        explorer(args.jours, symboles, args.frais, args.glissement, args.duree)
    elif args.mode == "live":
        from live_scanner import lancer_live

        lancer_live(args.une_fois)
    elif args.mode == "backtest":
        run_backtest(args.jours, symboles, args.frais, args.glissement, args.duree)
    elif args.mode == "labo":
        run_labo(args.jours, symboles, args.frais, args.glissement)

    return 0


if __name__ == "__main__":
    sys.exit(main())
