"""Tests for news_sentiment.analyzer.item_type_discriminator."""

from __future__ import annotations

import pytest

from news_sentiment.analyzer.item_type_discriminator import (
    ItemType,
    classify_item_type_from_url,
)


class TestClassifyItemTypeFromUrl:
    # --- original eight BUSINESS_ANNOUNCEMENT paths ---

    def test_business_path_classifies_as_business_announcement(self) -> None:
        url = "https://www.example.com/business/q2-results"
        assert classify_item_type_from_url(url) is ItemType.BUSINESS_ANNOUNCEMENT

    def test_tech_path_classifies_as_business_announcement(self) -> None:
        url = "https://www.example.com/tech/product-launch"
        assert classify_item_type_from_url(url) is ItemType.BUSINESS_ANNOUNCEMENT

    def test_markets_path_classifies_as_business_announcement(self) -> None:
        url = "https://www.example.com/markets/commodities"
        assert classify_item_type_from_url(url) is ItemType.BUSINESS_ANNOUNCEMENT

    def test_companies_path_classifies_as_business_announcement(self) -> None:
        url = "https://www.example.com/companies/acme-corp"
        assert classify_item_type_from_url(url) is ItemType.BUSINESS_ANNOUNCEMENT

    def test_startups_path_classifies_as_business_announcement(self) -> None:
        url = "https://www.example.com/startups/series-a"
        assert classify_item_type_from_url(url) is ItemType.BUSINESS_ANNOUNCEMENT

    def test_industry_path_classifies_as_business_announcement(self) -> None:
        url = "https://www.example.com/industry/fintech"
        assert classify_item_type_from_url(url) is ItemType.BUSINESS_ANNOUNCEMENT

    def test_innovation_path_classifies_as_business_announcement(self) -> None:
        url = "https://www.example.com/innovation/ai-chip"
        assert classify_item_type_from_url(url) is ItemType.BUSINESS_ANNOUNCEMENT

    def test_products_path_classifies_as_business_announcement(self) -> None:
        url = "https://www.example.com/products/new-release"
        assert classify_item_type_from_url(url) is ItemType.BUSINESS_ANNOUNCEMENT

    # --- three new investor-relations paths ---

    def test_investor_relations_path_classifies_as_business_announcement(self) -> None:
        url = "https://www.example.com/investor-relations/q2-results"
        assert classify_item_type_from_url(url) is ItemType.BUSINESS_ANNOUNCEMENT

    def test_ir_path_classifies_as_business_announcement(self) -> None:
        url = "https://www.example.com/ir/press"
        assert classify_item_type_from_url(url) is ItemType.BUSINESS_ANNOUNCEMENT

    def test_financial_results_path_classifies_as_business_announcement(self) -> None:
        url = "https://www.example.com/financial-results/2026-q2"
        assert classify_item_type_from_url(url) is ItemType.BUSINESS_ANNOUNCEMENT

    # --- fallback ---

    def test_unrecognised_path_classifies_as_unknown(self) -> None:
        url = "https://www.example.com/sports/football"
        assert classify_item_type_from_url(url) is ItemType.UNKNOWN
