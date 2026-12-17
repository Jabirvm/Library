"""Scan a Google Drive folder and write books.json.

Folder structure in Drive becomes shelf structure on the site:
subfolders of the main folder are shelves, and subfolders inside those
are sub-shelves, to any depth. Files directly in the main folder go on
an "Unsorted" shelf.
"""
import json
import os
import re
import sys
from datetime import datetime, timezone

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

ROOT_ID = os.environ["DRIVE_FOLDER_ID"].strip()
if "/folders/" in ROOT_ID:  # a full link was pasted: keep just the ID
    ROOT_ID = ROOT_ID.split("/folders/")[1]
ROOT_ID = re.split(r"[?/#&\s]", ROOT_ID)[0]
CREDS = json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"])

FOLDER = "application/vnd.google-apps.folder"
TYPE_OF = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "slides",
    "application/vnd.ms-powerpoint": "slides",
    "application/vnd.google-apps.presentation": "slides",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "doc",
    "application/vnd.google-apps.document": "doc",
    "application/epub+zip": "epub",
}

creds = service_account.Credentials.from_service_account_info(
    CREDS, scopes=["https://www.googleapis.com/auth/drive.readonly"]
)
drive = build("drive", "v3", credentials=creds, cache_discovery=False)


def make_book(f):
    title = re.sub(r"\.(pdf|pptx?|docx|epub)$", "", f["name"], flags=re.I)
    return {
        "title": title,
        "link": f["webViewLink"],
        "type": TYPE_OF[f["mimeType"]],
        "added": f["createdTime"][:10],
    }


def list_children(folder_id):
    token = None
    while True:
        resp = drive.files().list(
            q=f"'{folder_id}' in parents and trashed = false",
            fields="nextPageToken, files(id, name, mimeType, webViewLink, createdTime)",
            pageSize=1000,
            pageToken=token,
            supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        ).execute()
        yield from resp.get("files", [])
        token = resp.get("nextPageToken")
        if not token:
            break


def scan(folder_id):
    """Books directly in this folder plus sub-shelves, recursively. Empty folders are dropped."""
    books, shelves = [], []
    for f in list_children(folder_id):
        if f["mimeType"] == FOLDER:
            sub = scan(f["id"])
            if sub:
                shelves.append({"name": f["name"], **sub})
        elif f["mimeType"] in TYPE_OF:
            books.append(make_book(f))
    books.sort(key=lambda b: b["title"].lower())
    shelves.sort(key=lambda s: s["name"].lower())
    out = {}
    if books:
        out["books"] = books
    if shelves:
        out["shelves"] = shelves
    return out


print("Service account:", CREDS.get("client_email"))
print("Folder ID length:", len(ROOT_ID), "(a normal ID is about 33 characters)")
try:
    info = drive.files().get(fileId=ROOT_ID, fields="id,name,mimeType", supportsAllDrives=True).execute()
except HttpError as err:
    sys.exit(
        "Cannot open the library folder (" + str(err.resp.status) + ").\n"
        "Fix: in Google Drive, share the folder with the service account email shown above "
        "(Viewer), and make sure DRIVE_FOLDER_ID is only the ID from the folder's address "
        "(the part after /folders/)."
    )
if info["mimeType"] != FOLDER:
    sys.exit("DRIVE_FOLDER_ID points to a file, not a folder. Use the ID of the folder itself.")
print("Scanning folder:", info["name"])
root = scan(ROOT_ID)
shelves = root.get("shelves", [])
if root.get("books"):
    shelves.append({"name": "Unsorted", "books": root["books"]})


def count(node):
    return len(node.get("books", [])) + sum(count(s) for s in node.get("shelves", []))


result = {
    "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "shelves": shelves,
}
with open("books.json", "w", encoding="utf-8") as fh:
    json.dump(result, fh, indent=2, ensure_ascii=False)
    fh.write("\n")

print(f"Wrote {sum(count(s) for s in shelves)} books on {len(shelves)} top-level shelves")
