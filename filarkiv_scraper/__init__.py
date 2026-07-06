"""FilArkiv floorplan scraper.

A semi-automatic, consent-based tool that helps you retrieve building-case PDFs
for a Danish address from public.filarkiv.dk and then finds the highest-quality
floorplans, sections and measured drawings among them.

The design keeps a human in the loop for MitID authentication: the script never
handles your MitID credentials. It opens a real browser, you log in yourself,
and only then does the tool automate navigation, download and analysis.
"""

__version__ = "0.1.0"
