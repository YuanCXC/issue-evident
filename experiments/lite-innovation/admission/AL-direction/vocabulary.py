"""Frozen small vocabulary, no issue-derived synonyms or tuning."""
PAIRS=(('read','write'),('load','save'),('load','dump'),('encode','decode'),
       ('serialize','deserialize'),('import','export'),('get','set'),('add','remove'))
PHRASES={
'read':'read reads reading','write':'write writes writing wrote written',
'load':'load loads loading loaded','save':'save saves saving saved','dump':'dump dumps dumping dumped',
'encode':'encode encodes encoding encoded','decode':'decode decodes decoding decoded',
'serialize':'serialize serializes serializing serialized','deserialize':'deserialize deserializes deserializing deserialized',
'import':'import imports importing imported','export':'export exports exporting exported',
'get':'get gets getting got','set':'set sets setting','add':'add adds adding added','remove':'remove removes removing removed'}
DIRECTION={a:b for b,v in PHRASES.items() for a in v.split()}
FAULT=frozenset('fail fails failed failing failure error errors exception exceptions unexpected unexpectedly incorrect incorrectly wrong broken missing invalid crash crashes crashed crashing cannot unable not never raises raised throwing throws mismatch'.split())
