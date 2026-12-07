# clo: build the manual and the examples, run the tests.
#   make test       unit tests of every layer (texlua)
#   make test-tools self-tests of the Python tools (Mitsuba 3 where installed)
#   make doc        the manual, clo-doc.pdf
#   make examples   the three examples in examples/
#   make clean      remove build files and cached pictures
#   make distclean  also remove the PDFs and the WIF and Mitsuba exports

LUALATEX ?= lualatex
TEXLUA   ?= texlua
HERE     := $(CURDIR)
EXAMPLES := clo-houndstooth clo-tartan clo-hebridean-tweed clo-district-checks clo-patternbook

.PHONY: all test test-tools doc examples clean distclean
all: test doc examples

test:
	$(TEXLUA) tests/run-tests.lua

PYTHON ?= python3
test-tools:
	$(PYTHON) tools/clo_measure.py --self-test
	$(PYTHON) tools/clo_palette.py --self-test
	$(PYTHON) tools/clo_drape_render.py --self-test
	@if $(PYTHON) -c "import mitsuba" 2>/dev/null; then $(PYTHON) tools/clo_irawan.py --self-test; \
	else echo "Mitsuba 3 is not installed: skipping the self-test of clo_irawan.py"; fi

doc:
	TEXINPUTS="$(HERE)//:$(HERE)/..:" $(LUALATEX) -interaction=nonstopmode -halt-on-error clo-doc.tex
	TEXINPUTS="$(HERE)//:$(HERE)/..:" $(LUALATEX) -interaction=nonstopmode -halt-on-error clo-doc.tex

examples:
	cd examples && for f in $(EXAMPLES); do \
	  TEXINPUTS="$(HERE)//:$(HERE)/..:" $(LUALATEX) -interaction=nonstopmode -halt-on-error $$f.tex || exit 1; \
	done

clean:
	rm -rf *-clo examples/*-clo
	rm -f *.aux *.log *.out *.toc examples/*.aux examples/*.log examples/*.out

distclean: clean
	rm -f clo-doc.pdf examples/*.pdf examples/*.wif examples/*.wv examples/*.xml
