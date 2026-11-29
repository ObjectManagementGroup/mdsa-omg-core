-- Grammar rules (e.g. FEEL): a numbered list whose items start with an HTML
-- anchor "rule-...". GitHub and LaTeX number the list; alternatives (nested
-- numbered lists) are numbered i, ii, iii, as GitHub shows them, and in LaTeX
-- referenced as 2.i. The anchors become labels and the links to them rule
-- numbers in crossref-links.lua, which runs after this filter.
--   1. <a id="rule-textual-expression"></a>textual expression =
--      1. <a id="rule-textual-expression-i"></a>for expression | ... |
--      1. <a id="rule-textual-expression-ii"></a>disjunction ;
-- Grammar text is not prose: quotes stay straight.

local function is_grammar(list)
  local found = false
  list:walk({ RawInline = function(r)
    if r.format == 'html' and r.text:match('^<a%s+id="rule%-') then found = true end
  end })
  return found
end

local function grammar_list(el)
  if not is_grammar(el) then return nil end
  -- grammar text is not prose: keep straight quotes ("," and not “,”)
  el = el:walk({ Quoted = function(q)
    local mark = q.quotetype == 'DoubleQuote' and '"' or "'"
    local out = pandoc.Inlines({ pandoc.Str(mark) })
    out:extend(q.content)
    out:insert(pandoc.Str(mark))
    return out
  end })
  for _, item in ipairs(el.content) do
    for _, b in ipairs(item) do
      if b.t == 'OrderedList' then b.listAttributes = pandoc.ListAttributes(1, 'LowerRoman', 'Period') end
    end
  end
  return { pandoc.RawBlock('latex', '{\\renewcommand{\\theenumii}{\\roman{enumii}}\\makeatletter\\renewcommand{\\p@enumii}{\\theenumi.}\\makeatother'),
           el, pandoc.RawBlock('latex', '}') }
end

-- top-down: only the outermost list of a grammar is a grammar list
return { {
  traverse = 'topdown',
  OrderedList = function(el)
    local r = grammar_list(el)
    if r then return r, false end
  end,
} }
