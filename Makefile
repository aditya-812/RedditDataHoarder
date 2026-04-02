PYTHON   = python
PIP      = pip
OUTPUT   = downloads
DELAY    = 1.0

.PHONY: install run saved upvoted comments clean help

help:
	@echo.
	@echo  Reddit Data Hoarder - available targets:
	@echo.
	@echo    make install          Install all dependencies
	@echo    make run              Download everything (saved + upvoted + comments)
	@echo    make saved            Download saved posts only
	@echo    make upvoted          Download upvoted posts only
	@echo    make comments         Download saved comments only
	@echo    make clean            Delete the downloads folder
	@echo.
	@echo  Options (override on the command line):
	@echo    OUTPUT=path           Output directory  (default: downloads)
	@echo    DELAY=seconds         API delay in sec  (default: 1.0)
	@echo.
	@echo  Example:
	@echo    make run OUTPUT=D:\Archive DELAY=1.5
	@echo.

install:
	$(PIP) install -r requirements.txt

run:
	$(PYTHON) main.py --output $(OUTPUT) --delay $(DELAY)

saved:
	$(PYTHON) main.py --source saved --output $(OUTPUT) --delay $(DELAY)

upvoted:
	$(PYTHON) main.py --source upvoted --output $(OUTPUT) --delay $(DELAY)

comments:
	$(PYTHON) main.py --source comments --output $(OUTPUT) --delay $(DELAY)

clean:
	rmdir /s /q $(OUTPUT)
