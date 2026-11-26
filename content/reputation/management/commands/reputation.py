"""`manage.py reputation COMMAND` — a profile's work from a terminal or a CI
job: `calls` (every Google call the platform can make), `sync --profile ID`
(read the public profile and every review now, in this process), `insights
--profile ID` (what the reviews say, as JSON) and `export --profile ID [--out
PATH]` (the site's reviews file — the reviews a person chose to show, as YAML
— printed, or written where a Jekyll site keeps it, `_data/reviews.yml`).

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

    def handle(self, *args, command, profile=None, out=None, **options):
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
            text = services.public_yaml(row)
            if out:
                Path(out).write_text(text, encoding="utf-8")
                self.stdout.write(f"wrote {out}")
            else:
                self.stdout.write(text, ending="")
