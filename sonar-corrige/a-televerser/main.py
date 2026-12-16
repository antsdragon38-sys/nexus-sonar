import argparse

from backtest_labo import run_backtest, run_labo
from config import DUREE_MAX_BOUGIES, SYMBOLES_DEFAUT
from live_scanner import lancer_live


def main() -> None:
    parser = argparse.ArgumentParser(description="Nexus Sonar unifié (modulaire)")
    parser.add_argument("--mode", choices=["live", "backtest", "labo", "test", "explorer"], default="live")
    parser.add_argument("--jours", type=int, default=90)
    parser.add_argument("--symboles", nargs="+", default=SYMBOLES_DEFAUT)
    parser.add_argument("--frais", type=float, default=0.10, help="frais par ordre, en %%")
    parser.add_argument("--glissement", type=float, default=0.05, help="glissement, en %%")
    parser.add_argument("--duree", type=int, default=DUREE_MAX_BOUGIES, help="durée max d'un trade, en bougies")
    parser.add_argument("--une-fois", action="store_true", help="mode live : un seul scan puis arrêt")
    args = parser.parse_args()

    if args.mode == "test":
        from selftest import lancer_test
        lancer_test()
    elif args.mode == "explorer":
        from explorateur import explorer
        explorer(args.jours, args.symboles, args.frais, args.glissement, args.duree)
    elif args.mode == "live":
        lancer_live(args.une_fois)
    elif args.mode == "backtest":
        run_backtest(args.jours, args.symboles, args.frais, args.glissement, args.duree)
    elif args.mode == "labo":
        run_labo(args.jours, args.symboles, args.frais, args.glissement)


if __name__ == "__main__":
    main()