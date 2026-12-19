# Fiscal

Clean, comparable U.S. federal cash-flow series from the Daily Treasury Statement (2005 onward),
built only from Treasury's DTS API. Draft, work in progress.

Read [docs/METHOD.md](docs/METHOD.md): how the pieces fit, every problem solved so far,
and what is still open.

```bash
pip install pandas requests matplotlib openpyxl
python3 pipeline/refresh.py          # pull new days from Treasury, rebuild, validate
python3 -m http.server 8765          # dashboard at http://localhost:8765/dashboard/fiscal_dashboard.html
```


## License

Code and documentation: [MIT](LICENSE), © 2026 Gregory Simitian.
The underlying Daily Treasury Statement data is a U.S. government work and in the public domain.
