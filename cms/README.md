# 24 Consultant website admin (cms.24consultant.ca)

Separate from the portal: own sign-in, own data (`/var/lib/24cms`).

- Website messages and job applications (the public site's forms post to `/web/form`)
- Job openings shown on the careers pages (`/web/jobs.json`)
- Editing the text of every page of the public site, in all 9 languages, with history, undo and re-apply after a rebuild

Ships in the portal repository (folder `cms/`) but runs as its own service `cms24` on port 8095.
Server: `SITE_ROOT=/path/to/site bash /opt/24portal/app/cms/deploy/install.sh`; admin accounts: `python cms.py adduser EMAIL "Name"`;
after the static site is rebuilt or pulled again: `python cms.py reapply`.
