# clo: build the manual and the examples, run the tests.
#   make test       unit tests of every layer (texlua)
#   make doc        the manual, clo-doc.pdf
#   make examples   the three examples in examples/
#   make clean      remove build files and cached pictures
#   make distclean  also remove the PDFs and the WIF and Mitsuba exports

LUALATEX ?= lualatex
TEXLUA   ?= texlua
HERE     := $(CURDIR)
EXAMPLES := clo-houndstooth clo-tartan clo-hebridean-tweed

.PHONY: all test doc examples clean distclean
all: test doc examples

test:
	$(TEXLUA) tests/run-tests.lua

doc:
	$(LUALATEX) -interaction=nonstopmode -halt-on-error clo-doc.tex
	$(LUALATEX) -interaction=nonstopmode -halt-on-error clo-doc.tex

examples:
	cd examples && for f in $(EXAMPLES); do \
	  TEXINPUTS="$(HERE)//:" $(LUALATEX) -interaction=nonstopmode -halt-on-error $$f.tex || exit 1; \
	done

clean:
	rm -rf *-clo examples/*-clo
	rm -f *.aux *.log *.out *.toc examples/*.aux examples/*.log examples/*.out

distclean: clean
	rm -f clo-doc.pdf examples/*.pdf examples/*.wif examples/*.wv examples/*.xml
