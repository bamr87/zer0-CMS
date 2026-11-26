"""`manage.py reputation COMMAND` — a profile's work from a terminal or a CI
job: `calls` (every Google call the platform can make), `sync --profile ID`
(read the public profile and every review now, in this process), `insights
--profile ID` (what the reviews say, as JSON) and `export --profile ID [--out
PATH] [--format yaml|json]` (the site's reviews file — the reviews a person
chose to show — printed, or written where the site keeps it: YAML for a Jekyll
site's `_data/reviews.yml`, JSON for any other build, chosen by `--format` or
by an `--out` ending in `.json`).

A profile is named by its UUID public id. Nothing here posts a reply or edits
a profile: those go through a person's approval in the studio.
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from reputation import services
from reputation.google import Error, plan
from reputation.models import Profile


class Command(BaseCommand):
    help = "A Google Business Profile's calls, sync, insights and the site's reviews file."

    def add_arguments(self, parser):
        parser.add_argument("command", choices=["calls", "sync", "insights", "export"])
        parser.add_argument("--profile", help="The profile's public id (UUID).")
        parser.add_argument("--out", help="export: write the file here instead of printing it.")
        parser.add_argument(
            "--format",
            choices=["yaml", "json"],
            help="export: the file's format (default: json for a .json --out, else yaml).",
        )

    def handle(self, *args, command, profile=None, out=None, format=None, **options):
        if command == "calls":
            self.stdout.write(plan.describe())
            return
        row = Profile.objects.filter(public_id=profile).first() if profile else None
        if row is None:
            raise CommandError("name a profile by its public id: --profile <uuid>")
        if command == "sync":
            try:
                self.stdout.write(json.dumps(services.sync(row), indent=2, default=str))
            except Error as e:
                raise CommandError(f"Google: {e}") from e
        elif command == "insights":
            self.stdout.write(json.dumps(services.insights_for([row]), indent=2, default=str))
        else:
            as_json = format == "json" or (format is None and bool(out) and out.lower().endswith(".json"))
            text = services.public_json(row) if as_json else services.public_yaml(row)
            if out:
                Path(out).write_text(text, encoding="utf-8")
                self.stdout.write(f"wrote {out}")
            else:
                self.stdout.write(text, ending="")
