---
name: new-rule
description: Dodaje regułę walidacji Vxx do projektu HDiSED według jednego wzorca (test dbt, wpis w katalogu reguł, dokumentacja, test na danych z błędami). Używaj przy implementacji reguł V01–V16 w sesjach 7–9 lub przy dodawaniu nowej reguły.
argument-hint: "<ID reguły, np. V07>"
---

# Nowa reguła walidacji $ARGUMENTS

Wszystkie reguły mają ten sam kształt, żeby raport, bramka jakości i ewaluacja działały bez zmian.

## 1. Specyfikacja
- Odczytaj wiersz reguły `$ARGUMENTS` z `docs/context.md` §5 (nazwa, implementacja, ważność) oraz odpowiadający błąd z §6.
- Jeśli reguły nie ma w katalogu, zapytaj użytkownika o nazwę, grupę, ważność i sposób wykrycia, a potem dopisz ją do §5.

## 2. Katalog reguł
Dopisz wiersz do `dbt/seeds/validation_rules.csv`:
`rule_id,name,rule_group,severity,object_type,description`
Grupy: `attributes`, `geometry`, `topology`, `domain`. `object_type`: `node` albo `edge`.

## 3. Test dbt
- Reguły z wbudowanych testów dbt (`unique`, `not_null`, `accepted_values`, `relationships`) i makra `in_range`: dodaj test w `schema.yml` modelu staging z `name: <rule_id>_<opis>`.
- Pozostałe: plik `dbt/tests/<rule_id_lowercase>_<opis>.sql`, np. `v07_endpoint_mismatch.sql`.
- Każdy test zwraca kolumny: `object_id`, `details` (jsonb z wartościami pomiaru) oraz `geom`, jeśli dotyczy.
- Konfiguracja na górze pliku:
  ```sql
  {{ config(severity='warn', store_failures=true, tags=['validation', 'geometry'], meta={'rule_id': 'V07'}) }}
  ```
  `severity='error'` dla ERROR. Tolerancje tylko przez `var()` z wartością domyślną, nigdy na sztywno.
- Używaj funkcji PostGIS z indeksem GiST (`ST_DWithin` zamiast `ST_Distance < x` w złączeniach).

## 4. Włączenie do validation.issues
Upewnij się, że model `validation.issues` obejmuje nową tabelę wyników (zwykle przez makro iterujące po regułach z seeda). Sprawdź po `dbt build`, że wiersze reguły pojawiają się w `issues` z poprawnym `rule_id` i `severity`.

## 5. Weryfikacja na danych
- Czysta sieć: reguła zwraca 0 wierszy.
- Dane z wstrzykniętym błędem: reguła wykrywa obiekty z `ground_truth.csv` o `expected_rule = $ARGUMENTS`.
- Dodaj test pytest w `tests/validation/test_rules.py` sparametryzowany po `rule_id`, który ładuje mały zbiór testowy i sprawdza oba przypadki.

## 6. Dokumentacja
Opis reguły w `schema.yml` (pole `description`): co sprawdza, dlaczego to błąd w sieci wodociągowej, jaka tolerancja i ważność. Z tego powstaje `dbt docs`, czyli wymagany „opis reguł walidacji”.
