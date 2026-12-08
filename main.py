import argparse

from backtest_labo import run_backtest, run_labo
from config import SYMBOLES_DEFAUT
from live_scanner import lancer_live


def main() -> None:
    parser = argparse.ArgumentParser(description="Nexus Sonar unifié (modulaire)")
    parser.add_argument("--mode", choices=["live", "backtest", "labo"], default="live")
    parser.add_argument("--jours", type=int, default=90)
    parser.add_argument("--symboles", nargs="+", default=SYMBOLES_DEFAUT)
    parser.add_argument("--frais", type=float, default=0.10)
    parser.add_argument("--glissement", type=float, default=0.05)
    parser.add_argument("--duree", type=int, default=16)
    args = parser.parse_args()

    if args.mode == "live":
        lancer_live()
    elif args.mode == "backtest":
        run_backtest(args.jours, args.symboles, args.frais, args.glissement, args.duree)
    elif args.mode == "labo":
        run_labo(args.jours, args.symboles, args.frais, args.glissement)


if __name__ == "__main__":
    main()