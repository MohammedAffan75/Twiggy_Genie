import argparse


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Twiggy Genie dataset")
    parser.add_argument(
        "--if-empty",
        action="store_true",
        help="Only seed if restaurants table is empty",
    )
    parser.parse_args()
    # Dataset seeding will be implemented in Phase 2 (M2) alongside catalog models.
    print("Seed skeleton: models not yet defined (Phase 2).")


if __name__ == "__main__":
    main()
