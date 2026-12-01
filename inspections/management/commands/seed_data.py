import os
import csv
from pathlib import Path
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User, Group, Permission
from django.contrib.contenttypes.models import ContentType
from inspections.models import Product, Inspection, InspectionReview

class Command(BaseCommand):
    help = "Seeds auth groups, demo users per role, and product P-PLATE01 from product_details.csv"

    def handle(self, *args, **options):
        self.stdout.write(self.style.NOTICE("Seeding groups and permissions..."))

        # Create groups
        admin_group, _ = Group.objects.get_or_create(name='Administrator')
        engineer_group, _ = Group.objects.get_or_create(name='Engineer')
        supervisor_group, _ = Group.objects.get_or_create(name='Supervisor')

        # Permissions for Product
        product_ct = ContentType.objects.get_for_model(Product)
        product_perms = Permission.objects.filter(content_type=product_ct)
        for perm in product_perms:
            admin_group.permissions.add(perm)

        # Create Demo Users from Environment Variables
        admin_user = os.getenv('ADMIN_USERNAME', 'admin')
        admin_pass = os.getenv('ADMIN_PASSWORD', 'AdminPassword@123')

        eng_user = os.getenv('ENGINEER_USERNAME', 'engineer')
        eng_pass = os.getenv('ENGINEER_PASSWORD', 'EngineerPassword@123')

        sup_user = os.getenv('SUPERVISOR_USERNAME', 'supervisor')
        sup_pass = os.getenv('SUPERVISOR_PASSWORD', 'SupervisorPassword@123')

        # Admin user
        u_admin, created = User.objects.get_or_create(username=admin_user)
        u_admin.set_password(admin_pass)
        u_admin.is_staff = True
        u_admin.is_superuser = True
        u_admin.save()
        u_admin.groups.add(admin_group)
        self.stdout.write(f"  [+] Admin user '{admin_user}' {'created' if created else 'updated'}")

        # Engineer user
        u_eng, created = User.objects.get_or_create(username=eng_user)
        u_eng.set_password(eng_pass)
        u_eng.is_staff = False
        u_eng.is_superuser = False
        u_eng.save()
        u_eng.groups.add(engineer_group)
        self.stdout.write(f"  [+] Engineer user '{eng_user}' {'created' if created else 'updated'}")

        # Supervisor user
        u_sup, created = User.objects.get_or_create(username=sup_user)
        u_sup.set_password(sup_pass)
        u_sup.is_staff = False
        u_sup.is_superuser = False
        u_sup.save()
        u_sup.groups.add(supervisor_group)
        self.stdout.write(f"  [+] Supervisor user '{sup_user}' {'created' if created else 'updated'}")

        # Seed product from product_details.csv
        csv_path = Path('product_details.csv')
        if csv_path.exists():
            with open(csv_path, mode='r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    p_id = row['product_id'].strip()
                    p_name = row['product_name'].strip()
                    desc = row.get('description', '').strip()
                    prod, p_created = Product.objects.update_or_create(
                        product_id=p_id,
                        defaults={
                            'product_name': p_name,
                            'description': desc,
                        }
                    )
                    self.stdout.write(f"  [+] Product '{p_id}' ({p_name}) {'created' if p_created else 'updated'}")
        else:
            self.stdout.write(self.style.WARNING("product_details.csv not found in workspace root."))

        self.stdout.write(self.style.SUCCESS("Database seeding completed successfully!"))

