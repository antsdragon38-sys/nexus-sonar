import argparse
import inspect
import sys
from typing import Callable, List

from config import SYMBOLES_DEFAUT


def _parse_args(argv: List[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Nexus Sonar unifié (modulaire)")
    parser.add_argument(
        "--mode",
        choices=["live", "backtest", "labo", "test", "explorer"],
        default="live",
    )
    parser.add_argument("--jours", type=int, default=90)
    parser.add_argument("--symboles", nargs="+", default=SYMBOLES_DEFAUT)
    parser.add_argument("--frais", type=float, default=0.10, help="frais par ordre, en %")
    parser.add_argument("--glissement", type=float, default=0.05, help="glissement, en %")
    parser.add_argument("--duree", type=int, default=16, help="durée max d'un trade, en bougies")
    parser.add_argument(
        "--une-fois",
        action="store_true",
        help="mode live : un seul scan puis arrêt",
    )
    args = parser.parse_args(argv)

    if args.jours <= 0:
        parser.error("--jours doit être strictement positif")
    if args.duree <= 0:
        parser.error("--duree doit être strictement positif")
    return args


def _call_live_scanner(runner: Callable[..., None], une_fois: bool) -> None:
    params = inspect.signature(runner).parameters
    if "une_fois" in params:
        runner(une_fois=une_fois)
        return
    if une_fois:
        raise RuntimeError(
            "lancer_live() n'accepte pas encore le paramètre 'une_fois' ; impossible de garantir un seul scan."
        )
    runner()


def main(argv: List[str] | None = None) -> None:
    args = _parse_args(argv)

    if args.mode == "test":
        from selftest import lancer_test

        lancer_test()
        return

    if args.mode == "explorer":
        from explorateur import explorer

        explorer(args.jours, args.symboles, args.frais, args.glissement, args.duree)
        return

    if args.mode == "live":
        from live_scanner import lancer_live

        _call_live_scanner(lancer_live, args.une_fois)
        return

    from backtest_labo import run_backtest, run_labo

    if args.mode == "backtest":
        run_backtest(args.jours, args.symboles, args.frais, args.glissement, args.duree)
    elif args.mode == "labo":
        run_labo(args.jours, args.symboles, args.frais, args.glissement)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
