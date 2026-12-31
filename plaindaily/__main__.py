import argparse
import sys

from . import config, edition, feeds, store, summarize, web


def main():
    p = argparse.ArgumentParser(prog="plaindaily")
    p.add_argument("command", choices=["check", "collect", "build", "serve"],
                   help="check settings and the summarizer, collect feeds, build an edition, or serve the site")
    args = p.parse_args()
    try:
        cfg = config.load()
        if cfg["summarizer"] not in summarize.BACKENDS:
            raise config.ConfigError(f"summarizer must be one of {', '.join(summarize.BACKENDS)}")
    except config.ConfigError as e:
        print(f"Settings problem: {e}", file=sys.stderr)
        return 2
    if args.command == "serve":
        return web.serve(cfg)
    if args.command == "check":
        print(f"Settings OK: {len(cfg['sources'])} sources, {sum(len(s['feeds']) for s in cfg['sources'])} feeds")
        if cfg["summarizer"] == "none":
            return 0
        test = {"test": [{"id": "a1", "source": "test", "source_name": "Test", "title": "City council votes 5-2 to repair bridge",
                          "text": "The city council voted 5-2 on Monday to repair the Main Street bridge."}]}
        try:
            entry = next(summarize.summarize(cfg, test))["test"]
        except (summarize.SummarizerError, KeyError) as e:
            print(f"Summaries NOT working: {e}", file=sys.stderr)
            return 1
        print(f"Summaries OK: {entry['headline']}")
        return 0
    db = store.connect(cfg)
    if args.command == "collect":
        report = feeds.collect(cfg, db)
        for url, items, opinion, error in report:
            print(f"{'FAIL' if error else 'ok':4} {items:4} news {opinion:3} opinion dropped  {url}  {error or ''}")
        store.prune(db)
        return 0 if any(not r[3] for r in report) else 1
    return 0 if edition.build(cfg, db) else 1


if __name__ == "__main__":
    sys.exit(main())
