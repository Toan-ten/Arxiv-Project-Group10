"""Provider-specific semantics verified against upstream package sources."""
import pytest
from src.m2.parser import parse_versions
from src.m2.runner import validate_tables
from test_m2_acronym_glossary_recovery import parse, text, AC, GL

def child(root,name):
    p=root/name;p.mkdir();return p

@pytest.mark.parametrize('command,expected',[('acs','TM'),('acl','Tsetlin Machine'),('acf','Tsetlin Machine (TM)'),('Acf','Tsetlin Machine (TM)'),('acsp','TMs'),('aclp','Tsetlin Machines'),('acfp','Tsetlin Machines (TMs)'),('Aclp','Tsetlin Machines')])
def test_acronym_explicit_forms_and_plural(tmp_path,command,expected):
    assert expected+'!' in text(parse(tmp_path,'\\'+command+'{TM}!',AC))


def test_acronym_short_and_long_do_not_set_first_use_but_full_does(tmp_path):
    out=text(parse(tmp_path,r'\acs{TM}. \acl{TM}. \ac{TM}. \ac{TM}. \acresetall\acf{TM}. \ac{TM}.',AC))
    assert 'TM. Tsetlin Machine. Tsetlin Machine (TM). TM. Tsetlin Machine (TM). TM.' in out


def test_star_semantics_are_different_between_acronym_and_glossaries(tmp_path):
    out=text(parse(tmp_path,r'\ac*{TM}. \ac[4]{TM}. \ac{TM}.',AC))
    assert out.count('Tsetlin Machine (TM)')==2
    out=text(parse(child(tmp_path,'other'),r'\gls*[hyper=false]{ml}. \gls{ml}.',GL))
    assert out.count('machine learning (ML)')==1 and 'ML.' in out

@pytest.mark.parametrize('command,expected',[('acrshort','ML'),('acrlong','machine learning'),('acrfull','machine learning (ML)'),('Acrlongpl','Machine learnings'),('glsentryshort','ML'),('glsentrylong','machine learning')])
def test_glossary_explicit_access_does_not_change_first_use(tmp_path,command,expected):
    out=text(parse(tmp_path,'\\'+command+r'{ml}! \gls{ml}.',GL))
    assert expected+'!' in out and 'machine learning (ML).' in out


def test_glossary_hyper_modifier_and_insert_preserve_punctuation(tmp_path):
    out=text(parse(tmp_path,r"\gls+[hyper=false]{ml}['s].\acrshort{ml}[!].",GL))
    assert "machine learning's (ML)." in out and 'ML!.' in out


def test_glossary_shortcuts_use_glossary_state_rules(tmp_path):
    pre=GL.replace('acronym,nonumberlist','acronym,shortcuts,nonumberlist')
    out=text(parse(tmp_path,r'\acs{ml}. \ac*{ml}. \ac{ml}.',pre))
    assert 'ML. machine learning (ML). ML.' in out


def test_identical_definitions_collapse_but_conflicts_do_not(tmp_path):
    assert 'machine learning (ML)' in text(parse(tmp_path,r'\gls{ml}.',GL+r'\newacronym{ml}{ML}{machine learning}'))
    assert parse(child(tmp_path,'bad'),r'\gls{ml}.',GL+r'\newacronym{ml}{ML}{other}')['versions'][0]['status']=='parse_error'


def test_body_declaration_is_sequential_and_cannot_define_prior_use(tmp_path):
    pre=r'\usepackage{glossaries}'
    assert 'machine learning (ML)' in text(parse(tmp_path,r'\newacronym{ml}{ML}{machine learning}\gls{ml}.',pre))
    p=parse(child(tmp_path,'bad'),r'\gls{ml}. \newacronym{ml}{ML}{machine learning}',pre)
    assert p['versions'][0]['status']=='parse_error'


def test_body_acronym_list_preserves_labels_descriptions_and_citations(tmp_path):
    body=r'\begin{acronym}[TM]\acro{TM}{Tsetlin Machine \cite{k}}\end{acronym}\ac{TM}. More $x=y$.'
    p=parse(tmp_path,body,r'\usepackage{acronym}');out=text(p)
    assert out.count(r'Tsetlin Machine \cite{k}')==2 and 'More $x=y$.' in out
    assert any(n['kind']=='description' for n in p['elements'])


def test_nolist_does_not_emit_but_keeps_definitions(tmp_path):
    out=text(parse(tmp_path,r'\begin{acronym}\acro{TM}{Tsetlin Machine}\end{acronym}\ac{TM}.',r'\usepackage[nolist]{acronym}'))
    assert out.count('Tsetlin Machine')==1


def test_acro_provider_suffix_properties_first_use_and_reset(tmp_path):
    pre=r'\usepackage{acro}\DeclareAcronym{x}{short=LA,long=learning automaton,long-plural-form=learning automata,short-plural=s}'
    out=text(parse(tmp_path,r'\acs*{x}. \ac{x}. \acp{x}. \acreset{x}\Acf{x}.',pre))
    assert 'LA.' in out and 'learning automaton (LA).' in out and 'LAs.' in out and 'Learning automaton (LA).' in out


def test_acro_explicit_short_marks_used_and_float_uses_are_starred(tmp_path):
    pre=r'\usepackage{acro}\DeclareAcronym{x}{short=LA,long=learning automaton}'
    out=text(parse(tmp_path,r'\begin{figure}\caption{\ac{x}}\end{figure}\ac{x}. \acreset{x}\acs{x}. \ac{x}.',pre))
    assert out.count('learning automaton (LA)')==2 and 'LA. LA.' in out


def test_acro_cite_property_preserves_citation_and_own_bibliography(tmp_path):
    pre=r'\usepackage{acro}\DeclareAcronym{x}{short=X,long=model,cite=k}'
    p=parse(tmp_path,r'\ac{x}.',pre);assert r'\cite{k}' in text(p)
    assert p['bibtex'][0]['citation_key']=='k'


def test_generic_glossary_entry_does_not_invent_long_short_form(tmp_path):
    pre=r'\usepackage{glossaries}\newglossaryentry{cpu}{name=CPU,description={Central Processing Unit}}'
    out=text(parse(tmp_path,r'\gls{cpu}. \glspl{cpu}.',pre))
    assert 'CPU. CPUs.' in out and 'Central Processing Unit (CPU)' not in out


def test_newacro_and_body_state_are_not_guessed(tmp_path):
    pre=r'\usepackage{acronym}\newacro{TM}{Tsetlin Machine}'
    assert 'Tsetlin Machine (TM)' in text(parse(tmp_path,r'\ac{TM}.',pre))

@pytest.mark.parametrize('pre,body',[
    (GL,r'\gls[local=true]{ml}.'),
    (GL,r'\gls[unknown=1]{ml}.'),
    (AC,r'\ac[100]{TM}.'),
    (r'\usepackage{acro}\DeclareAcronym{x}{short=X,long=model,foreign={Other}}',r'\ac{x}.'),
    (r'\usepackage{acronym,acro}\acrodef{x}{model}\DeclareAcronym{x}{short=X,long=model}',r'\ac{x}.'),
])
def test_unproven_provider_scope_and_options_stay_error(tmp_path,pre,body):
    assert parse(tmp_path,body,pre)['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('declaration,expected',[
 (r'\newacronym{x}{X}{expanded term}','X. X.'),
 (r'\newabbreviation{x}{X}{expanded term}','expanded term (X). X.'),
 (r'\setabbreviationstyle[acronym]{long-short}\newacronym{x}{X}{expanded term}','expanded term (X). X.'),
])
def test_glossaries_extra_has_its_own_defaults(tmp_path,declaration,expected):
    out=text(parse(tmp_path,r'\gls{x}. \gls{x}.',r'\usepackage[acronym,nonumberlist]{glossaries-extra}'+declaration))
    assert expected in out


def test_extra_formatted_accessors_do_not_mark_first_use(tmp_path):
    pre=r'\usepackage[abbreviations]{glossaries-extra}\newabbreviation{x}{X}{expanded term}'
    out=text(parse(tmp_path,r'\glsfmtlong{x}. \glsfmtshort{x}. \gls{x}.',pre))
    assert 'expanded term. X. expanded term (X).' in out


def test_glossaries_default_acronym_formatter_uses_shortplural_not_generic_plural(tmp_path):
    pre=r'\usepackage{glossaries}\newacronym[plural={unused plural field},longplural=central processing units,firstplural={unused firstplural field}]{cpu}{CPU}{central processing unit}'
    out=text(parse(tmp_path,r'\glspl{cpu}. \glspl{cpu}. \acrshortpl{cpu}.',pre))
    assert 'central processing units (CPUs). CPUs. CPUs.' in out


def test_default_style_reassertion_after_declaration_is_not_a_style_change(tmp_path):
    pre=GL+r'\setacronymstyle{long-short}'
    assert 'machine learning (ML)' in text(parse(tmp_path,r'\gls{ml}.',pre))


def test_acro_nondefault_subsequent_style_preserves_long_content(tmp_path):
    pre=r'\usepackage{acro}\acsetup{subsequent-style=long}\DeclareAcronym{x}{short=X,long=expanded term}'
    assert 'expanded term (X). expanded term.' in text(parse(tmp_path,r'\ac{x}. \ac{x}.',pre))


def test_acro_does_not_invent_acronym_only_api(tmp_path):
    pre=r'\usepackage{acro}\DeclareAcronym{x}{short=X,long=expanded term}'
    assert parse(tmp_path,r'\acsu{x}.',pre)['versions'][0]['status']=='parse_error'


def test_raw_float_closing_whitespace_is_preserved(tmp_path):
    from src.m2.latex import Gatherer
    from src.m2.acronyms import Usage
    p=tmp_path/'main.tex';p.write_text(r'\documentclass{article}'+AC+r'\begin{document}Main.\end{document}',encoding='utf8')
    g=Gatherer(tmp_path);g.gather()
    raw=r'\begin {figure}\caption{\ac{TM}.}\end {figure}'
    out=Usage(g).raw(raw)
    assert out==r'\begin {figure}\caption{Tsetlin Machine (TM).}\end {figure}'


@pytest.mark.parametrize('hook', ['textsuperscript','textsubscript','text'])
def test_literal_text_wrappers_in_forms_keep_content(tmp_path,hook):
    pre=r'\usepackage{amsmath,acronym}\acrodef{x}[X]{model '+chr(92)+hook+'{two}}'
    p=parse(tmp_path,r'\ac{x}.',pre)
    assert 'model' in text(p) and 'two' in text(p)


@pytest.mark.parametrize('options', ['acronym=maybe','shortcuts=perhaps'])
def test_nonliteral_provider_boolean_is_rejected(tmp_path,options):
    pre=r'\usepackage['+options+r']{glossaries}\newacronym{x}{X}{expanded term}'
    assert parse(tmp_path,r'\gls{x}.',pre)['versions'][0]['status']=='parse_error'


def test_extra_unimplemented_category_attribute_is_not_silently_ignored(tmp_path):
    pre=r'\usepackage{glossaries-extra}\glssetcategoryattribute{acronym}{regular}{true}\newacronym{x}{X}{expanded term}'
    assert parse(tmp_path,r'\gls{x}.',pre)['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('wrapper', [r'\resizebox{\linewidth}{!}{INNER}',r'\multicolumn{2}{c}{INNER}',r'\captionof{table}{INNER}'])
def test_acronym_in_proved_visible_leaf_arguments(tmp_path,wrapper):
    body=r'\begin{table}'+wrapper.replace('INNER',r'\ac{TM} $x=y$ \cite{k}.')+r'\end{table}\ac{TM}.'
    out=text(parse(tmp_path,body,AC+r'\usepackage{graphicx,capt-of}'))
    assert out.count('Tsetlin Machine (TM)')==1 and r'\cite{k}' in out and '$x=y$' in out
    assert r'\ac{' not in out


def test_literal_source_wrapper_and_empty_macro_execute_only_visible_arguments(tmp_path):
    pre=AC+r'\usepackage{xcolor}\newcommand{\hide}[1]{}\newcommand{\visible}[1]{{\color{black}#1}}'
    body=r'\begin{table}\hide{\ac{TM}}\visible{\ac{TM} $x=y$}\end{table}\ac{TM}.'
    out=text(parse(tmp_path,body,pre))
    assert out.count('Tsetlin Machine (TM)')==1 and '$x=y$' in out and 'TM.' in out


def test_unknown_wrapper_does_not_make_argument_executable(tmp_path):
    p=parse(tmp_path,r'\begin{figure}\unknown{\ac{TM}}\end{figure}',AC)
    assert p['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('key', ['C/I','5G NR','AI/ML'])
def test_acronym_literal_csname_keys_are_not_paths_or_dynamic_tex(tmp_path,key):
    pre=r'\usepackage{acronym}\acrodef{'+key+r'}{expanded term}'
    assert 'expanded term ('+key+')' in text(parse(tmp_path,r'\ac{'+key+r'}.',pre))


def test_acronym_space_collisions_cannot_choose_definition_arbitrarily(tmp_path):
    pre=r'\usepackage{acronym}\acrodef{A B}{first}\acrodef{AB}{different}'
    assert parse(tmp_path,r'\ac{A B}.',pre)['versions'][0]['status']=='parse_error'


def test_acroextra_is_only_visible_in_list_not_inline_use(tmp_path):
    pre=r'\usepackage{acronym}'
    body=r'\begin{acronym}\acro{X}{expanded term\acroextra{ additional note $x=y$ \cite{k}}}\end{acronym}\ac{X}.'
    out=text(parse(tmp_path,body,pre))
    assert out.count('additional note')==1 and 'expanded term (X)' in out and r'\cite{k}' in out


def test_acronym_plural_can_be_declared_before_base(tmp_path):
    pre=r'\usepackage{acronym}\acrodefplural{x}[XX]{expanded plurals}\acrodef{x}[X]{expanded singular}'
    assert 'expanded plurals (XX).' in text(parse(tmp_path,r'\acp{x}.',pre))


def test_literal_inputs_in_acronym_environment_follow_same_version_paths(tmp_path):
    v=tmp_path/'v1';v.mkdir()
    (v/'main.tex').write_text(r'\documentclass{article}\usepackage[nolist]{acronym}\begin{document}\begin{acronym}\input defs\end{acronym}\ac{x}.\end{document}',encoding='utf8')
    (v/'defs.tex').write_text(r'\acro{x}[X]{expanded term}',encoding='utf8')
    p=parse_versions('2508.00001',[(1,v)])
    assert 'expanded term (X).' in text(p) and 'defs.tex' in p['versions'][0]['included_files']


def test_literal_acronym_input_cycle_is_rejected(tmp_path):
    v=tmp_path/'v1';v.mkdir()
    (v/'main.tex').write_text(r'\documentclass{article}\usepackage[nolist]{acronym}\begin{document}\begin{acronym}\input defs\end{acronym}\ac{x}.\end{document}',encoding='utf8')
    (v/'defs.tex').write_text(r'\input defs',encoding='utf8')
    assert parse_versions('2508.00001',[(1,v)])['versions'][0]['status']=='parse_error'



def test_acro_citations_follow_first_use_and_star_flags_not_only_full_display(tmp_path):
    pre=r'\usepackage{acro}\DeclareAcronym{x}{short=X,long=expanded term,cite=k}'
    body=r'\acs*{x}. \acs{x}. \ac{x}. \acf*{x}. \acf{x}.'
    out=text(parse(tmp_path,body,pre))
    # Unstarred short-first and explicitly full usage cite; starred forms never do.
    assert out.count(r'\cite{k}')==2
    assert r'X. X \cite{k}. X. expanded term (X). expanded term (X) \cite{k}.' in out


def test_loadglsentries_loads_source_defined_entries_with_path_provenance(tmp_path):
    v=tmp_path/'v1';v.mkdir()
    (v/'main.tex').write_text(r'\documentclass{article}\usepackage{glossaries}\loadglsentries{terms}\begin{document}\gls{x}.\end{document}',encoding='utf8')
    (v/'terms.tex').write_text(r'\newacronym{x}{X}{expanded term}',encoding='utf8')
    p=parse_versions('2508.00001',[(1,v)])
    assert 'expanded term (X).' in text(p) and 'terms.tex' in p['versions'][0]['included_files']


@pytest.mark.parametrize('target', ['../other-version/terms','missing','\\dynamic'])
def test_glossary_input_cannot_guess_paths_or_other_versions(tmp_path,target):
    v=tmp_path/'v1';v.mkdir()
    (v/'main.tex').write_text(r'\documentclass{article}\usepackage{glossaries}\loadglsentries{'+target+r'}\begin{document}\gls{x}.\end{document}',encoding='utf8')
    assert parse_versions('2508.00001',[(1,v)])['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('preamble', [r'\usepackage{acronym}\newacronym{x}{X}{word}',r'\usepackage{glossaries}\acrodef{x}{word}',r'\usepackage{acronym}\DeclareAcronym{x}{short=X,long=word}'])
def test_declarations_cannot_be_accepted_under_the_wrong_provider(tmp_path,preamble):
    assert parse(tmp_path,'Unrelated visible sentence.',preamble)['versions'][0]['status']=='parse_error'


def test_reloading_acronym_does_not_reset_existing_nolist_option(tmp_path):
    pre=r'\usepackage[nolist]{acronym}\usepackage{acronym}'
    out=text(parse(tmp_path,r'\begin{acronym}\acro{x}[X]{expanded term}\end{acronym}\ac{x}.',pre))
    assert out.count('expanded term')==1


def test_conflicting_package_options_cannot_choose_the_last_load(tmp_path):
    pre=r'\usepackage[nolist]{acronym}\usepackage[nolist=false]{acronym}'
    assert parse(tmp_path,r'\acrodef{x}{word}\ac{x}.',pre)['versions'][0]['status']=='parse_error'



def test_changed_plural_hook_cannot_silently_use_english_default(tmp_path):
    pre=GL+r'\renewcommand{\glspluralsuffix}{es}'
    assert parse(tmp_path,r'\glspl{ml}.',pre)['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('cmd',['acreset','acresetall'])
def test_glossary_shortcuts_do_not_invent_acronym_reset_api(tmp_path,cmd):
    pre=GL.replace('acronym,nonumberlist','acronym,shortcuts,nonumberlist')
    body=r'\gls{ml}. '+chr(92)+cmd+(r'{ml}' if cmd=='acreset' else '')+r'\gls{ml}.'
    assert parse(tmp_path,body,pre)['versions'][0]['status']=='parse_error'


def test_raw_leaf_local_environment_override_is_not_assumed_transparent(tmp_path):
    pre=AC+r'\usepackage{subcaption}\renewenvironment{subfigure}{}{}'
    p=parse(tmp_path,r'\begin{figure}\begin{subfigure}{.5\linewidth}\ac{TM}\end{subfigure}\end{figure}',pre)
    assert p['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('provider,key',[('glossaries','S/N'),('glossaries','I/O'),('acronym','RRT*')])
def test_literal_nonactive_label_characters_are_not_dynamic_tex(tmp_path,provider,key):
    if provider=='acronym':pre=r'\usepackage{acronym}\acrodef{'+key+r'}{expanded term}';call=r'\ac'
    else:pre=r'\usepackage{glossaries}\newacronym{'+key+'}{'+key+r'}{expanded term}';call=r'\gls'
    assert 'expanded term ('+key+')' in text(parse(tmp_path,call+'{'+key+'}.',pre))


def test_acroplural_in_list_is_a_modifier_not_a_visible_entry(tmp_path):
    pre=r'\usepackage{acronym}'
    body=r'\begin{acronym}\acro{x}[X]{term}\acroplural{x}[XX]{terms}\end{acronym}\acp{x}.'
    p=parse(tmp_path,body,pre);assert 'terms (XX).' in text(p)
    assert len([n for n in p['elements']if n['kind']=='item'])==1


def test_descriptionplural_and_literal_expansion_settings_keep_usage_fields(tmp_path):
    pre=r'\usepackage{glossaries}\newacronym[descriptionplural={index descriptions}]{x}{X}{expanded term}\glssetnoexpandfield{first}\glssetnoexpandfield{text}\glssetnoexpandfield{plural}'
    out=text(parse(tmp_path,r'\gls{x}. \glspl{x}.',pre))
    assert 'expanded term (X).' in out and 'Xs.' in out and 'index descriptions'not in out


@pytest.mark.parametrize('body',[r'\begin{table}\begin{tabular}{l}\gls{missing}\end{tabular}\end{table}',r'$\gls{missing}$'])
def test_provider_without_any_definition_cannot_certify_opaque_usage(tmp_path,body):
    assert parse(tmp_path,body,r'\usepackage{glossaries}')['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('command,value,expected',[('MakeLowercase','STEERING','steering'),('MakeUppercase','method','METHOD')])
def test_literal_ascii_case_in_source_forms_preserves_text(tmp_path,command,value,expected):
    pre=r'\usepackage{glossaries}\newacronym{x}{'+chr(92)+command+'{'+value+r'}}{expanded term}'
    assert 'expanded term ('+expected+')' in text(parse(tmp_path,r'\gls{x}.',pre))


def test_case_wrapper_cannot_casefold_citation_keys(tmp_path):
    pre=r'\usepackage{glossaries}\newacronym{x}{X}{\MakeLowercase{\cite{k}}}'
    assert parse(tmp_path,r'\gls{x}.',pre)['versions'][0]['status']=='parse_error'


def test_kernel_accent_in_form_preserves_the_visible_name(tmp_path):
    pre=r"\usepackage{acronym}\acrodef{x}{Cram\'{e}r bound}"
    out=text(parse(tmp_path,r'\ac{x}.',pre))
    assert 'Cramér bound (x)' in out


def test_raw_source_defined_zero_argument_acronym_alias_is_bounded(tmp_path):
    pre=AC+r'\usepackage{xspace}\newcommand{\modelname}{\ac{TM}\xspace}'
    out=text(parse(tmp_path,r'\begin{table}\begin{tabular}{l}\modelname\end{tabular}\end{table}\ac{TM}.',pre))
    assert out.count('Tsetlin Machine (TM)')==1 and 'TM.' in out


def test_raw_source_alias_with_unresolved_branch_is_rejected(tmp_path):
    pre=AC+r'\newcommand{\modelname}{\ifunknown\ac{TM}\fi}'
    assert parse(tmp_path,r'\begin{table}\modelname\end{table}',pre)['versions'][0]['status']=='parse_error'
