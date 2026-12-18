import unittest

from claves_publicas import LlavesPublicas


class LlavesPublicasTests(unittest.TestCase):
    def test_default_preserves_existing_keys(self):
        llaves = LlavesPublicas()

        self.assertEqual(llaves.hogar("private-household"), "private-household")
        self.assertEqual(llaves.familia("private-family"), "private-family")
        self.assertEqual(llaves.persona("private-person"), "private-person")

    def test_desvinculated_keys_keep_public_relations_without_matching_private_ids(self):
        llaves = LlavesPublicas(desvincular=True)
        private_household = "private-household-key"
        private_family = "private-family-key"
        private_person = "private-person-key"

        public_household = llaves.hogar(private_household)
        public_family = llaves.familia(private_family)
        public_person = llaves.persona(private_person)

        self.assertNotEqual(public_household, private_household)
        self.assertNotEqual(public_family, private_family)
        self.assertNotEqual(public_person, private_person)
        self.assertEqual(llaves.hogar(private_household), public_household)
        self.assertEqual(llaves.familia(private_family), public_family)
        self.assertEqual(llaves.persona(private_person), public_person)

        public_rows = {
            "hogares": {"hh_key": public_household},
            "familias": {"fam_key": public_family, "hh_key": public_household},
            "personas": {
                "person_key": public_person,
                "fam_key": public_family,
                "hh_key": public_household,
            },
        }
        self.assertEqual(public_rows["familias"]["hh_key"], public_rows["hogares"]["hh_key"])
        self.assertEqual(public_rows["personas"]["fam_key"], public_rows["familias"]["fam_key"])
        self.assertEqual(public_rows["personas"]["hh_key"], public_rows["hogares"]["hh_key"])
        self.assertTrue(
            {
                private_household,
                private_family,
                private_person,
            }.isdisjoint(
                {
                    public_household,
                    public_family,
                    public_person,
                }
            )
        )

    def test_new_export_generates_unrelated_public_ids(self):
        first_export = LlavesPublicas(desvincular=True)
        second_export = LlavesPublicas(desvincular=True)

        first_key = first_export.hogar("same-private-key")
        second_key = second_export.hogar("same-private-key")

        self.assertNotEqual(first_key, second_key)


if __name__ == "__main__":
    unittest.main()
