# 메일 한 통의 판정 기록. 운영 수집기(plant/ops/collector 의 mailauth)가 이 줄을 읽는다.
# 접속 주소·처리·판정 항목을 맨 앞에 둔다. 뒤의 Message-ID 와 보낸 사람은 상대가 마음대로 적는 값이라,
# 기본 형식처럼 앞에 오면 그 안에 가짜 주소와 판정을 적어 기록을 속일 수 있다.
log_format =<<EOD
src=$ip act=$action syms=[$symbols] id: <$mid>,$if_qid{ qid: <$>,}$if_smtp_from{ from: <$>,}
(default: $is_spam ($action): [$scores] [$symbols_scores_params]),
len: $len, time: $time_real$if_forced_action{, forced: $}
EOD
