# Daily Treasury Statement, cleaned

Clean, comparable U.S. federal cash-flow series from the Daily Treasury Statement (2005 onward),
built from Treasury's DTS API. The one exception: the T-bill interest estimate also uses two
Treasury debt datasets (bills outstanding and average bill rates). Draft, work in progress.

Read [docs/METHOD.md](docs/METHOD.md): how the pieces fit, every problem solved so far,
and what is still open.

```bash
pip install pandas requests matplotlib openpyxl
python3 pipeline/refresh.py          # pull from Treasury, rebuild, validate
python3 -m http.server 8765          # dashboard at http://localhost:8765/dashboard/fiscal_dashboard.html
```

The first run on a fresh clone pulls everything from 2005 (about 2 minutes); later runs
fetch only new days. All data is built locally under `data/`; none is stored in the repo.

## License

Code and documentation: [MIT](LICENSE), © 2026 Gregory Simitian.
The underlying Daily Treasury Statement data is a U.S. government work and in the public domain.
