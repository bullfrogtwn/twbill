"""Classify bank mail without treating subjects or senders as authentication."""








def test_each_supported_parser_declares_its_own_mail_filter():
    from twbill.banks.registry import default_registry

    registry = default_registry()
    assert set(registry.mail_filter_terms_by_bank) == set(registry.supported_bank_ids)
    assert registry.match_mail_filter("第一銀行信用卡帳單") == "first"
    assert registry.match_mail_filter("台灣大哥大電子帳單") is None
