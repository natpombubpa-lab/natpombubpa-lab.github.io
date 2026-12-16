"""
Publications agent: finds new papers by the lab's PI and adds them to
_data/sources.yaml, so the site's existing Auto Cite step can turn them
into citations on the Publications page.

It asks OpenAlex (a free, open index of scholarly works) for every work
linked to the PI's ORCID, keeps the types the site lists (articles,
reviews, preprints such as protocols.io, book chapters), and adds any DOI
that _data/sources.yaml doesn't have yet. New entries go at the top of the
file, newest first, with OpenAlex keywords as starting tags.

It never removes or edits existing entries. A paper you don't want on the
site can be listed in _data/publication-agent-ignore.yaml and the agent
will stop proposing it.

Settings come from environment variables (all optional):
  ORCID              ORCID to search (default: the PI's, below)
  SINCE              only works published on or after this date
                     (default 2016-01-01)
  OPENALEX_API_KEY   OpenAlex API key, if you add one as a repo secret
  OPENALEX_MAILTO    contact address OpenAlex asks polite clients to send
  OPENALEX_FILE      read results from a saved JSON file instead of the
                     network (used for testing)
"""

import json
import os
import re
import sys
import urllib.parse
import urllib.request

import yaml

DIRECTORY = os.path.dirname(os.path.realpath(__file__))
SOURCES_FILE = os.path.join(DIRECTORY, "_data", "sources.yaml")
IGNORE_FILE = os.path.join(DIRECTORY, "_data", "publication-agent-ignore.yaml")
SUMMARY_FILE = os.environ.get("SUMMARY_FILE", "")

ORCID = os.environ.get("ORCID", "0000-0003-3385-5331")
SINCE = os.environ.get("SINCE", "2016-01-01")

# OpenAlex work types that belong on the Publications page.
# Datasets, errata, retractions, dissertations and paratext are left out.
KEEP_TYPES = {"article", "review", "preprint", "book-chapter", "letter", "book"}

MAX_TAGS = 5


def normalize_doi(value):
    """Return a bare lowercase DOI from 'doi:..', 'https://doi.org/..' or '10..'."""
    if not value:
        return ""
    value = value.strip()
    value = re.sub(r"^(doi:|https?://(dx\.)?doi\.org/)", "", value, flags=re.I)
    return value.lower()


def site_dois():
    with open(SOURCES_FILE, encoding="utf8") as f:
        sources = yaml.safe_load(f) or []
    found = set()
    for entry in sources:
        if isinstance(entry, dict) and str(entry.get("id", "")).lower().startswith("doi:"):
            found.add(normalize_doi(entry["id"]))
    return found


def ignored_dois():
    if not os.path.isfile(IGNORE_FILE):
        return set()
    with open(IGNORE_FILE, encoding="utf8") as f:
        data = yaml.safe_load(f) or []
    return {normalize_doi(str(item)) for item in data}


def fetch_openalex():
    if os.environ.get("OPENALEX_FILE"):
        with open(os.environ["OPENALEX_FILE"], encoding="utf8") as f:
            return json.load(f)["results"]

    params = {
        "filter": f"author.orcid:{ORCID},from_publication_date:{SINCE}",
        "select": "doi,title,publication_date,type,keywords",
        "sort": "publication_date:desc",
        "per-page": "200",
        "cursor": "*",
    }
    if os.environ.get("OPENALEX_API_KEY"):
        params["api_key"] = os.environ["OPENALEX_API_KEY"]
    if os.environ.get("OPENALEX_MAILTO"):
        params["mailto"] = os.environ["OPENALEX_MAILTO"]

    results = []
    while params["cursor"]:
        url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, headers={"User-Agent": "lab-website-publications-agent"})
        with urllib.request.urlopen(request, timeout=60) as response:
            page = json.load(response)
        results.extend(page.get("results", []))
        params["cursor"] = page.get("meta", {}).get("next_cursor")
    return results


def yaml_scalar(text):
    """Quote a tag safely for YAML."""
    return json.dumps(text, ensure_ascii=False)


def entry_text(work):
    lines = [f"- id: doi:{work['doi']}", "  extra-links:", "    - type: journal"]
    keywords = sorted(work.get("keywords") or [], key=lambda k: k.get("score") or 0, reverse=True)
    tags = [k.get("display_name") for k in keywords if k.get("display_name")]
    tags = tags[:MAX_TAGS]
    if tags:
        lines.append("  tags:")
        lines += [f"    - {yaml_scalar(tag)}" for tag in tags]
    return "\n".join(lines) + "\n"


def main():
    have = site_dois()
    skip = ignored_dois()
    works = fetch_openalex()

    new = {}
    for work in works:
        doi = normalize_doi(work.get("doi"))
        if not doi or work.get("type") not in KEEP_TYPES:
            continue
        if doi in have or doi in skip or doi in new:
            continue
        work["doi"] = doi
        new[doi] = work

    new_works = sorted(new.values(), key=lambda w: w.get("publication_date") or "", reverse=True)

    print(f"OpenAlex returned {len(works)} works for ORCID {ORCID}; "
          f"the site lists {len(have)} DOIs; {len(new_works)} new.")

    summary = []
    for work in new_works:
        line = f"- {work.get('publication_date', '????')}: {work.get('title', '(no title)')} (doi:{work['doi']})"
        print(line)
        summary.append(line)

    if SUMMARY_FILE:
        with open(SUMMARY_FILE, "w", encoding="utf8") as f:
            f.write("\n".join(summary) + ("\n" if summary else ""))

    if not new_works:
        return 0

    with open(SOURCES_FILE, encoding="utf8") as f:
        existing = f.read()
    block = "\n".join(entry_text(w) for w in new_works)
    with open(SOURCES_FILE, "w", encoding="utf8") as f:
        f.write(block + "\n" + existing)

    # make sure the file still parses before anyone sees it
    with open(SOURCES_FILE, encoding="utf8") as f:
        yaml.safe_load(f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
